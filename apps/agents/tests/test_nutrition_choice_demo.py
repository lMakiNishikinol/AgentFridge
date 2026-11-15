from copy import deepcopy
import pytest
from test_nutrition_rag_acceptance import synthetic_reference, offline_http
from fridge_agents.analysis.local_choice import analyse_choice
from fridge_agents.analysis.nutrition_rag import NutritionRagClient

INPUT = dict(request_id='synthetic', food_name='未命中名称',food_state='raw',
             weight_g='250',as_of='2026-11-15T00:00:00Z')


def client(catalog):
    return NutritionRagClient('https://example.invalid','test-only-'+'x'*32,catalog)


def test_two_step_explicit_choice_uses_complete_local_record(synthetic_reference,offline_http):
    raw=deepcopy(INPUT)
    rag=client(synthetic_reference)
    first=analyse_choice(synthetic_reference,raw,nutrition_rag=rag)
    assert first['used_record'] is None
    assert first['result']['nutrition_for_weight'] is None
    assert first['nutrition_suggestions']['items'][0]['record_id']=='raw-demo'
    second=analyse_choice(synthetic_reference,raw,choice={'record_id':'raw-demo','reason':'explicit caller'},nutrition_rag=rag)
    assert second['result']['nutrition_for_weight']['energy_kcal']=='62.50'
    assert second['used_record']['nutrients']['energy_kcal']=='25'
    assert second['backend_confirmed'] is False
    assert second['raw_input']==raw==INPUT
    assert second['effective_input']['food_name']=='番茄'
    assert first['catalog_digest']==second['catalog_digest']
    assert len(offline_http[0])==1


@pytest.mark.parametrize('record_id,status',[('absent','record_not_found'),('cooked-demo','food_state_mismatch')])
def test_choice_must_exist_and_match_state(synthetic_reference,offline_http,record_id,status):
    result=analyse_choice(synthetic_reference,INPUT,choice={'record_id':record_id,'reason':'caller'},nutrition_rag=client(synthetic_reference))
    assert result['selection_status']==status
    assert result['result']['status']=='needs_input'
    assert result['result']['nutrition_for_weight'] is None
    assert offline_http[0]==[]


def test_search_service_failure_remains_explicit(synthetic_reference,offline_http):
    offline_http[1]['status']=500
    result=analyse_choice(synthetic_reference,INPUT,nutrition_rag=client(synthetic_reference))
    assert result['nutrition_suggestions']['status']=='unavailable'
    assert result['result']['status']=='needs_input'
    assert result['used_record'] is None


def test_missing_weight_does_not_assume_grams(synthetic_reference,offline_http):
    result=analyse_choice(synthetic_reference,INPUT|{'weight_g':None},choice={'record_id':'raw-demo','reason':'caller'})
    assert 'weight_g' in result['result']['missing_fields']
    assert result['result']['nutrition_for_weight'] is None


def test_choice_without_state_requests_input(synthetic_reference):
    result=analyse_choice(synthetic_reference,INPUT|{'food_state':None},choice={'record_id':'raw-demo','reason':'caller'})
    assert result['selection_status']=='needs_input'
    assert result['used_record'] is None


def test_removed_record_not_recovered_from_old_suggestions(synthetic_reference,offline_http):
    rag=client(synthetic_reference)
    analyse_choice(synthetic_reference,INPUT,nutrition_rag=rag)
    synthetic_reference.nutrition.clear()
    result=analyse_choice(synthetic_reference,INPUT,choice={'record_id':'raw-demo','reason':'old candidate'},nutrition_rag=rag)
    assert result['selection_status']=='record_not_found'
    assert len(offline_http[0])==1


@pytest.mark.parametrize('choice',[{}, {'record_id':'raw-demo','reason':''}])
def test_selection_requires_explicit_basis(synthetic_reference,choice):
    with pytest.raises(ValueError,match='EXPLICIT_CHOICE_REQUIRED'):
        analyse_choice(synthetic_reference,INPUT,choice=choice)
