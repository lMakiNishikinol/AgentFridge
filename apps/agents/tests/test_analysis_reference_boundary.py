"""Frozen-reference consumer boundaries; synthetic offline evidence only."""
from decimal import Decimal

import pytest

from test_analysis_consumption import (
    bridge, condition, evidence, payload, rehash, run, storage_selection,
)


@pytest.mark.parametrize('anchor', [[], {}, None, 7, True, 'unsupported'])
def test_invalid_rule_anchor_returns_structured_error(payload, anchor):
    storage_selection(payload, [condition()], stored_at='2026-11-09T08:00:00Z')
    record = payload['handoff']['data_view']['manifest']['storage_rules'][0]['record']
    record.update(anchor=anchor, min_days=1, max_days=2)
    rehash(payload)
    payload['authority']['raw_request'] = payload['effective_input'].copy()
    payload['authority']['provided_fields'] = bridge.capture_provided_fields(payload['authority']['raw_request'])
    evidence(payload)
    result = run(payload)
    assert result.status == 'error'
    assert result.error.code == 'INVALID_STORAGE_RULE'
    assert result.storage_advice.rule_id is None
    assert result.input_snapshot['manifest']['storage_rules'][0]['record']['anchor'] == anchor


@pytest.mark.parametrize('energy', ['0.0000', '25.0000'])
def test_missing_weight_retains_matched_per_100g_and_sources(payload, energy):
    payload['effective_input'].pop('weight_g')
    record = payload['handoff']['data_view']['manifest']['nutrition_records'][0]['record']
    record['nutrients']['energy_kcal'] = energy
    rehash(payload)
    payload['authority']['raw_request'] = payload['effective_input'].copy()
    payload['authority']['provided_fields'] = bridge.capture_provided_fields(payload['authority']['raw_request'])
    evidence(payload)
    result = run(payload)
    assert result.status == 'needs_input'
    assert 'weight_g' in result.missing_fields
    assert result.reference_queries['nutrition']['status'] == 'matched'
    assert result.nutrition_record_id == 'nutrition_demo'
    assert result.nutrition_per_100g.energy_kcal == Decimal(energy)
    assert result.nutrition_per_100g.protein_g is None
    assert result.nutrition_for_weight is None
    assert result.input_snapshot['manifest']['nutrition_records'][0]['record'] == record
    assert result.input_snapshot['manifest']['source_versions']


def test_missing_weight_does_not_bypass_reference_field_validation(payload):
    payload['effective_input'].pop('weight_g')
    record = payload['handoff']['data_view']['manifest']['nutrition_records'][0]['record']
    record['nutrients']['unsupported_nutrient'] = '1'
    rehash(payload)
    payload['authority']['raw_request'] = payload['effective_input'].copy()
    payload['authority']['provided_fields'] = bridge.capture_provided_fields(payload['authority']['raw_request'])
    evidence(payload)
    result = run(payload)
    assert result.status == 'error'
    assert result.error.code == 'INVALID_NUTRITION_REFERENCE'
    assert result.nutrition_for_weight is None
    assert result.input_snapshot['manifest']['nutrition_records'][0]['record'] == record


@pytest.mark.parametrize('with_weight', [False, True])
@pytest.mark.parametrize('fields', [
    [('carbs_g', '1'), ('carbohydrate_g', '99')],
    [('carbohydrate_g', '99'), ('carbs_g', '1')],
    [('carbs_g', None), ('carbohydrate_g', None)],
])
def test_frozen_reference_rejects_duplicate_nutrient_aliases(payload, with_weight, fields):
    if not with_weight:
        payload['effective_input'].pop('weight_g')
    record = payload['handoff']['data_view']['manifest']['nutrition_records'][0]['record']
    record['nutrients'].update(fields)
    rehash(payload)
    payload['authority']['raw_request'] = payload['effective_input'].copy()
    payload['authority']['provided_fields'] = bridge.capture_provided_fields(payload['authority']['raw_request'])
    evidence(payload)

    result = run(payload)

    assert result.status == 'error'
    assert result.error.code == 'DUPLICATE_NUTRIENT_MAPPING'
    assert result.nutrition_per_100g is None
    assert result.nutrition_for_weight is None or result.nutrition_for_weight.carbohydrate_g is None
    assert result.input_snapshot['manifest']['nutrition_records'][0]['record'] == record
