"""Selection errors must retain independent facts; all records are synthetic."""
from copy import deepcopy

import pytest

from fridge_agents.analysis.local_choice import analyse_choice
from fridge_agents.analysis.leftovers import assess_leftovers
from fridge_agents.analysis.schemas import AnalysisInput
from test_nutrition_rag_acceptance import synthetic_reference


@pytest.mark.parametrize('food_state,record_id,status', [
    ('cooked', 'absent', 'record_not_found'),
    ('cooked', 'raw-demo', 'food_state_mismatch'),
    (None, 'raw-demo', 'needs_input'),
])
def test_failed_choice_keeps_independent_rejection_and_packaging(
        synthetic_reference, monkeypatch, food_state, record_id, status):
    raw = dict(request_id='synthetic', food_name='unmatched', food_state=food_state,
               confirmed_leftover=True, leftover_history=dict(spoilage_reported=True),
               as_of='2026-11-15T00:00:00Z', label_expiry_date='2026-11-20',
               label_source=dict(source_id='label-synthetic', title='Synthetic label',
                                 url='https://example.invalid/label', version='1'))
    original = deepcopy(raw)
    baseline = assess_leftovers(AnalysisInput.model_validate(raw))

    def forbidden(*args, **kwargs):
        raise AssertionError('FAILED_SELECTION_MUST_NOT_START_GRAPH_OR_COMPUTE')

    monkeypatch.setattr('fridge_agents.analysis.local_choice.build_analysis_agent', forbidden)
    result = analyse_choice(synthetic_reference, raw,
        choice=dict(record_id=record_id, reason='explicit synthetic choice'), nutrition_rag=object())
    assert result['selection_status'] == status
    assert result['backend_confirmed'] is False
    assert result['used_record'] is None
    assert result['nutrition_suggestions'] is None
    assert result['raw_input'] == result['effective_input'] == raw == original
    analysis = result['result']
    assert analysis['status'] == 'needs_input'
    assert analysis['nutrition_for_weight'] is None
    assert analysis['leftover_advice'] == baseline.model_dump(mode='json')
    assert analysis['leftover_advice']['decision'] == 'do_not_store'
    assert analysis['storage_advice']['label_expiry_date'] == '2026-11-20'
    assert analysis['storage_advice']['sources'][0]['source_id'] == 'label-synthetic'
    assert analysis['storage_advice']['sources'][0]['version'] == '1'
