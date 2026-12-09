"""Offline food-analysis cases and one-turn weight follow-ups."""
import json
import sys
from pathlib import Path
from unittest.mock import Mock

from langchain.tools import tool

from fridge_agents.analysis.graph import build_analysis_agent
from fridge_agents.analysis.schemas import AnalysisInput, AnalysisResult, Catalog
from fridge_agents.analysis.tools import AnalysisTools, build_catalog_tools
from fridge_agents.analysis.weight_followup import ItemScope, WeightAnswer, WeightFollowup
from fridge_agents.orchestration.tools import build_orchestration_tools


def weight_followup(raw, tools, answer):
    request = raw | {'request_id': 'joint-weight-' + answer['status'], 'weight_g': None}
    agent = Mock(wraps=build_analysis_agent(tools))
    analyze = build_orchestration_tools(Mock(), agent).analyze
    initial = analyze.invoke({'request': request}).model_dump(mode='json')
    assert initial['status'] == 'needs_input'
    assert 'weight_g' in initial['missing_fields']
    assert initial['nutrition_for_weight'] is None

    scope = ItemScope(request["request_id"], 0, 1)
    flow = WeightFollowup(scope, AnalysisInput.model_validate(request),
                          AnalysisResult.model_validate(initial))
    reply_id = request['request_id'] + '-reply'
    retry_inputs = []

    def recalculate(item, retry):
        assert item == scope
        assert item.food_index == 0  # The other food item must never be sent for recalculation.
        retry_inputs.append(request | {'weight_g': str(retry.weight_g)})
        return analyze.invoke({'request': retry.model_dump(mode='json')})

    def submit(key, reply):
        result = flow.submit(scope, key, WeightAnswer.model_validate(reply), recalculate)
        return retry_inputs[-1] if retry_inputs else None, result.model_dump(mode='json')

    for wrong_scope in (ItemScope(scope.task_id, 1, 1), ItemScope(scope.task_id, 0, 2)):
        try:
            flow.submit(wrong_scope, reply_id, WeightAnswer.model_validate(answer), recalculate)
        except ValueError:
            pass
        else:
            raise AssertionError("A different item or input version accepted the reply")

    assert agent.invoke.call_count == 1
    retry, final = submit(reply_id, answer)
    replay = None
    if retry is not None:
        assert agent.invoke.call_count == 2
        assert request['weight_g'] is None and retry == request | {'weight_g': '180'}
        assert final['status'] == 'ready'
        assert 'weight_g' not in final['missing_fields']
        assert final['nutrition_for_weight']['energy_kcal'] == '180.00'
        calls_before_replay = agent.invoke.call_count
        replay_input, replay_result = submit(reply_id, answer.copy())
        assert replay_input == retry and replay_result == final
        assert agent.invoke.call_count == calls_before_replay
        replay = {'same_result': True, 'additional_analysis_calls': agent.invoke.call_count - calls_before_replay}
    else:
        assert agent.invoke.call_count == 1
        assert final['weight_g'] is None and final['nutrition_for_weight'] is None
        assert final['nutrition_per_100g'] == initial['nutrition_per_100g']
    return {'initial_input': request, 'initial_result': initial,
            'initial_flow_status': 'waiting_for_weight', 'reply_id': reply_id,
            'question': flow.question, 'answer': answer,
            'reply_replay': replay,
            'retry_input': retry, 'final_result': final, 'analysis_calls': agent.invoke.call_count,
            'flow_status': flow.status}


def run():
    directory = Path(__file__).resolve().with_name("food_analysis_joint")
    raw = json.loads((directory / 'input.json').read_text(encoding='utf-8'))
    records = json.loads((directory / 'catalog.json').read_text(encoding='utf-8'))
    catalog = Catalog.model_validate(records)
    ambiguous = catalog.model_copy(deep=True)
    ambiguous.nutrition.append(ambiguous.nutrition[0].model_copy(update={'record_id': 'fixture_second'}))

    @tool
    def unavailable(food_name: str) -> list[dict]:
        """Simulate a failing local nutrition lookup."""
        raise RuntimeError('synthetic lookup failure')

    normal = build_catalog_tools(catalog)
    failure = AnalysisTools(unavailable, normal.storage_lookup, normal.mode)
    cases = [('normal', normal, {}, True), ('skip', normal, {}, False),
             ('missing_weight', normal, {'weight_g': None}, True),
             ('ambiguous', build_catalog_tools(ambiguous), {}, True),
             ('lookup_failure', failure, {}, True)]
    report = {}
    for name, tools, changes, requested in cases:
        request = raw | changes | {'request_id': 'joint-' + name}
        agent = Mock(wraps=build_analysis_agent(tools))
        analyze = build_orchestration_tools(Mock(), agent).analyze
        output = analyze.invoke({'request': request}) if requested else None
        assert agent.invoke.call_count == int(requested)
        report[name] = {'input': request, 'analysis_requested': requested,
                        'analysis_calls': agent.invoke.call_count,
                        'skip_reason': None if requested else 'analysis_not_requested',
                        'result': output.model_dump(mode='json') if output is not None else None}
    results = {name: case['result'] for name, case in report.items()}
    assert results['normal']['status'] == 'ready'
    assert results['normal']['nutrition_for_weight']['energy_kcal'] == '250.00'
    for name, missing in [('missing_weight', 'weight_g'), ('ambiguous', 'nutrition_record_id')]:
        assert results[name]['status'] == 'needs_input'
        assert missing in results[name]['missing_fields']
        assert results[name]['nutrition_for_weight'] is None
    assert len(results['ambiguous']['nutrition_candidates']) == 2
    assert results['lookup_failure']['status'] == 'error'
    assert results['lookup_failure']['error']['code'] == 'SOURCE_TOOL_FAILED'
    assert results['lookup_failure']['nutrition_for_weight'] is None
    return {'mode': 'synthetic_offline', 'cases': report, 'weight_followups': {
        'provided': weight_followup(raw, normal, {'status': 'provided', 'weight_g': '180'}),
        'unknown': weight_followup(raw, normal, {'status': 'unknown'}),
    }}


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    print(json.dumps(run(), ensure_ascii=False, indent=2))
