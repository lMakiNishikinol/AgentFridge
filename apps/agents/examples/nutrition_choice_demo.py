"""python examples/nutrition_choice_demo.py；只用MockTransport，不访问服务。"""
import json
from unittest.mock import patch
import httpx
from fridge_agents.analysis.local_choice import analyse_choice
from fridge_agents.analysis.nutrition_rag import NutritionRagClient
from fridge_agents.analysis.schemas import Catalog


def run_demo():
    catalog = Catalog.model_validate({'mode': 'reference', 'nutrition': [{
        'record_id': 'synthetic-tomato-raw', 'food_name': '番茄', 'food_state': 'raw',
        'nutrients': {'energy_kcal': '25', 'protein_g': '1', 'fat_g': '0',
                      'carbohydrate_g': '4', 'fiber_g': '1', 'sodium_mg': '2'},
        'source': {'source_id': 'synthetic-only', 'title': '合成资料，非食品依据',
                   'url': 'https://example.invalid/synthetic', 'version': 'demo-1'}}], 'storage': []})
    original = {'request_id': 'demo-1', 'food_name': '未命中名称', 'food_state': 'raw',
                'weight_g': '250', 'as_of': '2026-11-15T00:00:00Z'}
    client = NutritionRagClient('https://example.invalid', 'synthetic-only-'+'x'*32, catalog)
    real = httpx.Client
    calls = []
    def handle(request):
        calls.append(str(request.url))
        return httpx.Response(200, json={'data': [{'record_id': 'synthetic-tomato-raw', 'score': .99}],
                                        'request_id': 'synthetic-request'})
    def mocked(**kwargs):
        return real(transport=httpx.MockTransport(handle), **kwargs)
    with (patch.object(httpx.HTTPTransport, 'handle_request', side_effect=AssertionError('REAL_HTTP_FORBIDDEN')),
          patch.object(httpx, 'Client', side_effect=mocked)):
        first = analyse_choice(catalog, original, nutrition_rag=client)
        second = analyse_choice(catalog, original,
            choice={'record_id': 'synthetic-tomato-raw', 'reason': '调用方查看候选后明确选择'},
            nutrition_rag=client)
    return {'notice': '离线合成演示，不是后端确认或发布', 'http_calls': len(calls),
            'step_1': first, 'step_2': second}


if __name__ == '__main__':
    import sys
    sys.stdout.reconfigure(encoding='utf-8')
    print(json.dumps(run_demo(), ensure_ascii=False, indent=2))
