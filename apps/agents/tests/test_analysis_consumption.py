"""固定DTO依赖的离线替身；不证明真实后端、授权或数据库连通。"""
import json
import os
from copy import deepcopy
from datetime import datetime, UTC
from pathlib import Path

import pytest
import fridge_bridge.analysis as bridge
from fridge_bridge.contracts import digest
from fridge_agents.analysis.graph import build_analysis_agent
from fridge_agents.analysis.handoff import AnalysisContext, ConsumptionError, consume_receipt, validate_context
from fridge_agents.analysis.tools import build_view_tools

NOW = datetime(2026, 11, 9, 8, 1, 30, tzinfo=UTC)
# Fixtures belong to the checkout, not the installed distribution. A wheel's
# module directory has no source-package fixtures sibling.
FIXTURE_PATH = Path(os.environ.get('AF_TEST_ANALYSIS_FIXTURE',
    str(Path(__file__).resolve().parents[3] / 'packages/bridge-contracts/fixtures/analysis_v1.json')))


def rehash(context):
    manifest = context['handoff']['data_view']['manifest']
    manifest['references'] = []
    for group in ('nutrition_records', 'storage_rules', 'source_versions'):
        for entry in manifest[group]:
            entry['ref']['content_digest'] = digest(entry['record'])
            manifest['references'].append(deepcopy(entry['ref']))
    context['handoff']['data_view']['manifest_digest'] = digest(manifest)


@pytest.fixture
def payload():
    data = json.loads(FIXTURE_PATH.read_text(encoding='utf-8'))
    context = {'authority': data['authority'], 'handoff': data['handoff'],
               'as_of': NOW.isoformat(), 'effective_input': {
                   'request_id': 'synthetic', 'food_name': '示例食品', 'food_id': 'food-demo',
                   'food_state': 'raw', 'weight_g': '250.00000000', 'as_of': NOW.isoformat()}}
    authority, handoff = context['authority'], context['handoff']
    authority['example_only'] = handoff['example_only'] = False
    handoff['candidate'].update(eligibility='eligible', missing_fields=[])
    handoff['data_view']['eligibility'].update(status='eligible', can_publish=True,
                                               reason_codes=[], authority_revision=6)
    authority['raw_request'] = deepcopy(context['effective_input'])
    authority['provided_fields'] = bridge.capture_provided_fields(authority['raw_request'])
    evidence(context)
    for group in ('nutrition_records', 'storage_rules'):
        for entry in handoff['data_view']['manifest'][group]:
            entry['record']['food_id'] = 'food-demo'
            entry['record']['food_state'] = 'raw'
            entry['record']['applicability'] = {name: {'mode': 'any'} for name in
                                              ('brand','product_sku','recipe_id','food_part','edible_portion')}
    rehash(context)
    return context


def evidence(context):
    authority = context['authority']
    authority['field_evidence'] = []
    for field in bridge.capture_provided_fields(context['effective_input']):
        value = context['effective_input']
        for part in field.split('.'):
            value = value[part]
        authority['field_evidence'].append({'field': field, 'value': value, 'source_kind': 'user_explicit',
             'evidence_ref': 'synthetic-evidence', 'evidence_version': 1,
             'confirmation_version': 2, 'confirmed_by': 'user_example'})


def run(payload):
    context = AnalysisContext.model_validate(payload)
    return build_analysis_agent(build_view_tools(context), clock=lambda: NOW).invoke(
        {'input': payload['effective_input']})['result']


def test_fixed_view_core_and_snapshot(payload):
    result = run(payload)
    assert result.nutrition_for_weight.energy_kcal == 62.50
    assert result.nutrition_for_weight.fiber_g is None
    assert result.reference_queries['nutrition']['status'] == 'matched'
    assert result.calculation_versions['calculation_version'] == 'nutrition-decimal50-v1'
    assert result.input_snapshot['effective_input']['weight_g'] == '250.00000000'
    assert result.status == 'needs_input'  # 保存规则样例没有可执行期限


@pytest.mark.parametrize('old,expected', [(None,'unknown'),(False,'unknown'),(True,'confirmed_leftover')])
def test_legacy_confirmation(payload, old, expected):
    if old is not None:
        payload['authority']['raw_request']['confirmed_leftover'] = old
        payload['authority']['provided_fields'].append('confirmed_leftover')
        payload['effective_input']['confirmed_leftover'] = old
    assert run(payload).confirmation_status == expected


@pytest.mark.parametrize('new,old', [('confirmed_leftover',False),('confirmed_not_leftover',True)])
def test_cross_field_conflict(payload,new,old):
    payload['authority']['raw_request'].update(leftover_confirmation=new,confirmed_leftover=old)
    payload['authority']['provided_fields'] += ['leftover_confirmation','confirmed_leftover']
    assert run(payload).error.code == 'EXPLICIT_CONFIRMATION_CONFLICT'


def test_default_false_not_explicit_conflict(payload):
    payload['authority']['raw_request'].update(leftover_confirmation='confirmed_leftover',confirmed_leftover=False)
    payload['authority']['provided_fields'].append('leftover_confirmation')
    payload['effective_input']['confirmed_leftover'] = True
    payload['authority']['field_evidence'].append({'field':'leftover_confirmation', 'value':'confirmed_leftover',
        'source_kind':'user_explicit','evidence_ref':'synthetic-confirmation','evidence_version':1,
        'confirmation_version':2,'confirmed_by':'user_example'})
    assert run(payload).confirmation_status == 'confirmed_leftover'


@pytest.mark.parametrize('field', ['weight_g','food_state','food_id'])
def test_independent_fact_evidence_required(payload,field):
    payload['authority']['field_evidence'] = [e for e in payload['authority']['field_evidence'] if e['field'] != field]
    assert run(payload).error.code == 'FACT_EVIDENCE_REQUIRED'


@pytest.mark.parametrize('field,value,code', [('scope','failed','UNVERIFIABLE'),('grant','revoked','AUTH_REVOKED'),
    ('lease_status','stale','LEASE_EXPIRED')])
def test_authority_fail_closed(payload,field,value,code):
    payload['authority']['verification'][field] = value
    if field == 'grant':
        payload['authority']['verification']['revoked_at'] = '2026-11-09T08:01:00Z'
    assert run(payload).error.code == code


def test_scope_before_conflicts(payload):
    payload['authority']['binding']['food_index'] = 1
    assert run(payload).error.code == 'SCOPE_MISMATCH'


def test_historical_asof_not_authority_clock(payload):
    with pytest.raises(ConsumptionError,match='VIEW_EXPIRED'):
        validate_context(payload,payload['effective_input'],now=datetime(2026,11,10,tzinfo=UTC))


def test_selected_id_does_not_bypass_view(payload):
    payload['effective_input']['nutrition_record_id']='absent'
    assert run(payload).error.code == 'REFERENCE_NOT_IN_VIEW'


def test_unknown_conditions_not_wildcard(payload):
    del payload['handoff']['data_view']['manifest']['nutrition_records'][0]['record']['applicability']['brand']
    rehash(payload)
    result=run(payload)
    assert result.reference_queries['nutrition']['status']=='missing'
    assert result.nutrition_for_weight is None


def test_duplicate_applicable_records_ambiguous(payload):
    records=payload['handoff']['data_view']['manifest']['nutrition_records']
    second=deepcopy(records[0]);second['ref']['id']=second['record']['record_ref']='second'
    records.append(second);rehash(payload)
    assert run(payload).reference_queries['nutrition']['status']=='ambiguous'


def test_out_of_range_preserves_raw(payload):
    payload['handoff']['data_view']['manifest']['nutrition_records'][0]['record']['nutrients']['energy_kcal']='1.000000001'
    rehash(payload)
    result=run(payload)
    assert result.calculation_error['code']=='CALCULATION_OUT_OF_RANGE'
    assert result.input_snapshot['manifest']['nutrition_records'][0]['record']['nutrients']['energy_kcal']=='1.000000001'


def test_receipt_binding():
    data=json.loads(FIXTURE_PATH.read_text(encoding='utf-8'))
    request=bridge.AnalysisPublicationRequest.model_validate(data['publication_request'])
    receipt=bridge.AnalysisPublicationReceipt.model_validate(data['publication_receipt'])
    assert consume_receipt(request,receipt).outcome=='published'
    receipt.operation_id='another'
    with pytest.raises(ConsumptionError,match='PUBLICATION_RECEIPT_MISMATCH'):
        consume_receipt(request,receipt)


@pytest.mark.parametrize('failure', ['calculation','tool'])
def test_spoilage_survives_new_path_failures(payload,failure):
    from langchain.tools import tool
    from fridge_agents.analysis.tools import AnalysisTools
    payload['effective_input'].update(confirmed_leftover=True,food_state='cooked',
        leftover_history={'spoilage_reported':True})
    payload['authority']['raw_request']=deepcopy(payload['effective_input'])
    payload['authority']['provided_fields']=bridge.capture_provided_fields(payload['authority']['raw_request'])
    evidence(payload)
    record=payload['handoff']['data_view']['manifest']['nutrition_records'][0]['record']
    record['food_state']='cooked'
    record['nutrients']['energy_kcal']='1.000000001'
    rehash(payload)
    context=AnalysisContext.model_validate(payload)
    tools=build_view_tools(context)
    if failure=='tool':
        @tool
        def broken(food_name:str)->list[dict]:
            """模拟失败，不进行任何真实调用。"""
            raise RuntimeError('synthetic-secret')
        tools=AnalysisTools(broken,tools.storage_lookup,tools.mode,tools.context)
    result=build_analysis_agent(tools,clock=lambda:NOW).invoke({'input':payload['effective_input']})['result']
    assert result.status=='error'
    assert result.leftover_advice.decision=='do_not_store'
    assert result.error.code==('SOURCE_TOOL_FAILED' if failure=='tool' else 'CALCULATION_OUT_OF_RANGE')
    assert 'synthetic-secret' not in result.model_dump_json()


@pytest.mark.parametrize('new', [[],{},1,True,'invalid'])
def test_malformed_confirmation_is_structured(payload,new):
    payload['authority']['raw_request']['leftover_confirmation']=new
    payload['authority']['provided_fields'].append('leftover_confirmation')
    assert run(payload).error.code=='INVALID_LEFTOVER_CONFIRMATION'


def test_core_alias_collision_structured():
    from fridge_agents.analysis.nutrition import calculate_portion
    result=calculate_portion({'carbohydrate_g':'1','carbs_g':'1'},'100',item_ref='x',food_ref='food')
    assert result.error.code=='DUPLICATE_NUTRIENT_MAPPING'


@pytest.mark.parametrize('invalid', [None, [], {}, 7, True, '', 'not-a-date',
    '2026-11-09T08:01:30', '2026-11-09T08:01:31Z'])
def test_invalid_fixed_time_is_structured_before_any_tool(payload, invalid):
    from langchain.tools import tool
    from fridge_agents.analysis.tools import AnalysisTools
    payload['effective_input']['as_of'] = invalid
    context = AnalysisContext.model_validate(payload)
    calls = []

    @tool
    def forbidden(food_name: str) -> list[dict]:
        """Must not run for invalid effective-input timestamps."""
        calls.append(food_name)
        raise AssertionError('INVALID_INPUT_REACHED_SOURCE_TOOL')

    tools = AnalysisTools(forbidden, forbidden, 'reference', context)
    state = build_analysis_agent(tools, clock=lambda: NOW).invoke({'input': payload['effective_input']})
    result = state['result']
    assert result.status == 'error'
    assert result.error.code == 'FIXED_AS_OF_REQUIRED'
    assert result.missing_fields == ['as_of']
    assert state['trace'] == ['check_input']
    assert calls == []


def test_fixed_time_accepts_equivalent_aware_offset(payload):
    payload['effective_input']['as_of'] = '2026-11-09T16:01:30+08:00'
    result = run(payload)
    assert result.error is None
    assert result.nutrition_for_weight.energy_kcal == 62.50


def storage_selection(payload, conditions, **inputs):
    from fridge_agents.analysis.references import select_records
    from fridge_agents.analysis.schemas import AnalysisInput
    records = payload['handoff']['data_view']['manifest']['storage_rules']
    template = deepcopy(records[0])
    records.clear()
    for index, condition in enumerate(conditions):
        entry = deepcopy(template)
        entry['ref']['id'] = entry['record']['rule_ref'] = f'storage-{index}'
        entry['record']['conditions'] = condition
        records.append(entry)
    payload['effective_input'].update(storage='fridge', opened=False, temperature_c='4')
    payload['effective_input'].update(inputs)
    rehash(payload)
    return select_records(AnalysisContext.model_validate(payload),
                          AnalysisInput.model_validate(payload['effective_input']), 'storage')


def condition(**changes):
    return dict(storage='fridge', opened=False, min_temperature_c='0', max_temperature_c='4') | changes


@pytest.mark.parametrize('opened', [False, True])
def test_storage_selection_opening_state(payload, opened):
    selection = storage_selection(payload, [condition(opened=False), condition(opened=True)], opened=opened)
    assert selection.status == 'matched'
    assert selection.selected.ref.id == f'storage-{int(opened)}'
    assert [c['eligibility'] for c in selection.candidates] == (
        ['eligible', 'ineligible'] if not opened else ['ineligible', 'eligible'])


@pytest.mark.parametrize('storage,temperature,index', [('fridge','4',0), ('freezer','-18',1)])
def test_storage_selection_fridge_freezer(payload, storage, temperature, index):
    selection = storage_selection(payload, [condition(), condition(storage='freezer',
        min_temperature_c='-25',max_temperature_c='-18')], storage=storage,temperature_c=temperature)
    assert selection.status == 'matched'
    assert selection.selected.ref.id == f'storage-{index}'


@pytest.mark.parametrize('temperature,index', [('0',0),('4',0),('8',1),('12',1)])
def test_storage_selection_disjoint_temperature_ranges(payload, temperature, index):
    selection = storage_selection(payload, [condition(),condition(min_temperature_c='8',max_temperature_c='12')],
                                  temperature_c=temperature)
    assert selection.status == 'matched'
    assert selection.selected.ref.id == f'storage-{index}'


def test_storage_selection_truly_identical_conditions_ambiguous(payload):
    selection = storage_selection(payload,[condition(),condition()])
    assert selection.status == 'ambiguous'
    assert all(c['eligibility']=='eligible' for c in selection.candidates)


@pytest.mark.parametrize('field', ['storage','opened','temperature_c'])
def test_storage_selection_missing_input_needs_input(payload,field):
    selection = storage_selection(payload,[condition()],**{field:None})
    assert selection.status == 'missing'
    assert selection.candidates[0]['eligibility'] == 'needs_input'
    assert field in selection.missing_fields


@pytest.mark.parametrize('field', ['storage','opened','min_temperature_c','max_temperature_c'])
def test_storage_selection_missing_rule_condition_needs_input(payload,field):
    rule = condition(); del rule[field]
    selection = storage_selection(payload,[rule])
    assert selection.candidates[0]['eligibility'] == 'needs_input'
    assert f'storage_rule.conditions.{field}' in selection.missing_fields


def test_storage_mismatch_not_hidden_by_missing_temperature(payload):
    selection=storage_selection(payload,[condition(opened=True)],temperature_c=None)
    assert selection.candidates[0]['eligibility']=='ineligible'
    assert 'CONDITION_MISMATCH:opened' in selection.candidates[0]['reasons']


def test_storage_explicit_selection_cannot_bypass_condition(payload):
    selection=storage_selection(payload,[condition(opened=True)],storage_rule_id='storage-0')
    assert selection.status=='missing'
    assert selection.selected is None
    assert selection.candidates[0]['eligibility']=='ineligible'


def test_storage_overlapping_boundary_is_real_ambiguity(payload):
    selection=storage_selection(payload,[condition(),condition(min_temperature_c='4',max_temperature_c='8')])
    assert selection.status=='ambiguous'  # 两个闭区间都包含4℃


@pytest.mark.parametrize('changes', [dict(opened='false'),dict(storage=[]),
    dict(min_temperature_c='NaN'),dict(max_temperature_c=True),dict(min_temperature_c='5')])
def test_storage_invalid_conditions_are_errors(payload,changes):
    with pytest.raises(ConsumptionError,match='INVALID_STORAGE_RULE'):
        storage_selection(payload,[condition(**changes)])


def test_graph_uses_unique_applicable_storage_rule(payload):
    storage_selection(payload,[condition(opened=False),condition(opened=True)],
                      stored_at='2026-11-09T08:00:00Z')
    for entry in payload['handoff']['data_view']['manifest']['storage_rules']:
        entry['record'].update(anchor='stored_at',min_days=1,max_days=2)
    rehash(payload)
    payload['authority']['raw_request']=deepcopy(payload['effective_input'])
    payload['authority']['provided_fields']=bridge.capture_provided_fields(payload['authority']['raw_request'])
    evidence(payload)
    result=run(payload)
    assert result.reference_queries['storage']['status']=='matched'
    assert result.storage_advice.rule_id=='storage-0'
    assert result.storage_advice.recommended_use_by_max.isoformat()=='2026-11-11T08:00:00+00:00'


@pytest.mark.parametrize('field,value', [('as_of',42),('as_of',None),
    ('leftover_history',True),('leftover_history',42),('leftover_history',3.5)])
def test_malformed_effective_facts_return_error_not_python_exception(payload,field,value):
    payload['effective_input'][field]=value
    result=run(payload)
    assert result.status=='error'
    assert result.error.code in {'INVALID_INPUT','FIXED_AS_OF_REQUIRED'}
