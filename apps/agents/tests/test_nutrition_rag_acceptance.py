"""Synthetic reference-mode catalog exercises transport only, not approved food evidence.

All HTTP is MockTransport; no service, embedding, database or model is contacted.
"""
import json

import httpx
import pytest

from fridge_agents.analysis.graph import build_analysis_agent
from fridge_agents.analysis.nutrition_rag import NutritionRagClient
from fridge_agents.analysis.schemas import Catalog
from fridge_agents.analysis.tools import build_catalog_tools
from fridge_bridge.nutrition_rag import NutritionIdentity, nutrition_catalog_id


@pytest.fixture
def synthetic_reference():
    # Reference mode is necessary to test this client, not a claim of authority.
    source = dict(source_id='synthetic-only', title='Synthetic transport fixture',
                  url='https://example.invalid/synthetic', version='test-1')
    return Catalog.model_validate(dict(mode='reference', nutrition=[
        dict(record_id='raw-demo', food_name='番茄', aliases=['西红柿'], food_state='raw',
             nutrients=dict(energy_kcal='25', fat_g='0'), source=source),
        dict(record_id='cooked-demo', food_name='熟番茄', aliases=[], food_state='cooked',
             nutrients=dict(energy_kcal='30'), source=source),
    ], storage=[]))


@pytest.fixture
def offline_http(monkeypatch):
    real_client = httpx.Client
    calls = []
    state = {'status': 200, 'body': {'data': [{'record_id': 'raw-demo', 'score': 0.8}],
                                  'request_id': 'synthetic-request'}}

    def handle(request):
        calls.append(request)
        if state.get('timeout'):
            raise httpx.ReadTimeout('synthetic timeout', request=request)
        if 'content' in state:
            return httpx.Response(state['status'], content=state['content'])
        return httpx.Response(state['status'], json=state['body'])

    def client(**kwargs):
        assert kwargs['trust_env'] is False
        assert kwargs['follow_redirects'] is False
        return real_client(transport=httpx.MockTransport(handle), **kwargs)

    def deny_real_network(*args, **kwargs):
        raise AssertionError('OFFLINE_ACCEPTANCE_FORBIDS_REAL_HTTP')

    monkeypatch.setattr(httpx.HTTPTransport, 'handle_request', deny_real_network)
    monkeypatch.setattr(httpx, 'Client', client)
    return calls, state


def invoke(catalog, value):
    client = NutritionRagClient('https://example.invalid', 'test-only-' + 'x' * 32, catalog)
    return build_analysis_agent(build_catalog_tools(catalog), nutrition_rag=client).invoke(
        {'input': dict(request_id='synthetic', food_name='未命中名称', food_state='raw',
                       weight_g='250', as_of='2026-11-15T00:00:00Z') | value})


def assert_no_nutrition_fact(state):
    result = state['result']
    assert result.status == 'needs_input'
    assert result.nutrition_record_id is None
    assert result.nutrition_per_100g is None
    assert result.nutrition_for_weight is None
    assert result.nutrition_sources == []
    assert 'nutrition_reference' in result.missing_fields


@pytest.mark.parametrize('scenario,expected', [
    ('empty', 'ok'), ('timeout', 'unavailable'),
    ('renamed_data', 'unavailable'), ('object_data', 'unavailable'),
])
def test_api_boundary_never_supplies_nutrition_facts(synthetic_reference, offline_http, scenario, expected):
    calls, response = offline_http
    if scenario == 'empty':
        response['body']['data'] = []
    elif scenario == 'timeout':
        response['timeout'] = True
    elif scenario == 'renamed_data':
        response['body']['items'] = response['body'].pop('data')
    else:
        response['body']['data'] = {'hits': response['body']['data']}
    state = invoke(synthetic_reference, {})
    assert_no_nutrition_fact(state)
    assert state['nutrition_suggestions'].status == expected
    assert state['nutrition_suggestions'].items == []
    assert len(calls) == 1


def test_candidate_discovery_does_not_fill_numeric_facts(synthetic_reference, offline_http):
    calls, _ = offline_http
    state = invoke(synthetic_reference, {})
    assert_no_nutrition_fact(state)
    suggestions = state['nutrition_suggestions']
    assert suggestions.status == 'ok'
    assert suggestions.items[0].record_id == 'raw-demo'
    assert suggestions.items[0].food_name == '番茄'
    assert suggestions.items[0].aliases == ['西红柿']
    assert 'nutrients' not in suggestions.items[0].model_dump()
    assert state['trace'].count('suggest_nutrition') == 1
    assert len(calls) == 1
    request = calls[0]
    identities = [NutritionIdentity(**item.model_dump(include={
        'record_id', 'food_name', 'food_state', 'aliases'})) for item in synthetic_reference.nutrition]
    assert request.url.path == '/v1/nutrition/search'
    assert json.loads(request.content) == dict(query='未命中名称', food_state='raw', top_k=5,
        catalog_id=nutrition_catalog_id(identities), catalog_size=2)


@pytest.mark.parametrize('failure', [
    'unknown_id', 'wrong_state', 'duplicate_id', 'over_top_k', 'invalid_score',
    'extra_numeric_fact', 'malformed_json', 'http_409', 'http_500',
])
def test_invalid_candidates_are_unavailable_without_numeric_fallback(
        synthetic_reference, offline_http, failure):
    calls, response = offline_http
    hit = response['body']['data'][0]
    if failure == 'unknown_id':
        hit['record_id'] = 'absent'
    elif failure == 'wrong_state':
        hit['record_id'] = 'cooked-demo'
    elif failure == 'duplicate_id':
        response['body']['data'] *= 2
    elif failure == 'over_top_k':
        response['body']['data'] = [dict(record_id=f'id-{i}', score=0.5) for i in range(6)]
    elif failure == 'invalid_score':
        hit['score'] = 2
    elif failure == 'extra_numeric_fact':
        hit['energy_kcal'] = '999'
    elif failure == 'malformed_json':
        response['content'] = b'not-json'
    else:
        response['status'] = int(failure.split('_')[1])
    state = invoke(synthetic_reference, {})
    assert_no_nutrition_fact(state)
    assert state['nutrition_suggestions'].status == 'unavailable'
    assert state['nutrition_suggestions'].items == []
    assert len(calls) == 1


@pytest.mark.parametrize('value', [
    dict(food_name='番茄'), dict(food_name='西红柿'),
    dict(food_name='番茄', nutrition_record_id='raw-demo'),
    dict(nutrition_record_id='raw-demo'), dict(nutrition_record_id='absent'),
])
def test_exact_lookup_or_explicit_selection_never_queries_rag(
        synthetic_reference, offline_http, value):
    calls, _ = offline_http
    state = invoke(synthetic_reference, value)
    assert calls == []
    assert 'nutrition_suggestions' not in state
    assert 'suggest_nutrition' not in state['trace']
    if value.get('food_name') in {'番茄', '西红柿'}:
        assert state['result'].nutrition_for_weight.energy_kcal == 62.50
