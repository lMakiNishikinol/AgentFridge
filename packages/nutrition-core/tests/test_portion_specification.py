"""A新制定的份量规范黄金测试；不声称兼容尚未实现的T06份量执行器。"""
from dataclasses import replace
from decimal import Inexact, ROUND_DOWN, getcontext, localcontext

import pytest
from fridge_nutrition import (ANALYSIS, LEGACY, Basis, Density, Item, Nutrient,
    NutritionError, Quantity, Versions, calculate, kj_to_kcal, parse_decimal)

UNITS = {'energy_kcal': 'kcal', 'protein_g': 'g', 'fat_g': 'g',
         'carbs_g': 'g', 'fiber_g': 'g', 'sodium_mg': 'mg'}


def item(value='1', weight='100', **changes):
    result = Item('item-1', 'food-1', {k: Nutrient(value, u) for k, u in UNITS.items()},
                  Basis('per_100g', '100', 'g'), Quantity(weight, 'g'))
    return replace(result, **changes)


@pytest.mark.parametrize('field', ['source_ref', 'source_version'])
@pytest.mark.parametrize('bad', [True, 1, ['source'], {'id': 'source'}, ' ', '\t'])
def test_density_reference_rejects_truthy_nonidentifiers(field, bad):
    density = replace(Density('1', 'food-1', 'source', 'v1'), **{field: bad})
    result = calculate([item(quantity=Quantity('100', 'ml'), density=density)], ANALYSIS)
    assert result.status == 'error'
    assert result.error.code == 'INVALID_DENSITY_REFERENCE'
    assert all(value is None for value in result.nutrients.values())


@pytest.mark.parametrize('changes', [
    {'basis': Basis([], '100', 'g')},
    {'basis': Basis('batch', '100', [])},
    {'quantity': Quantity('100', [])},
    {'quantity': Quantity('100', 'ml'), 'density': {'grams_per_ml': '1'}},
    {'quantity': Quantity('100', 'ml'), 'density': True},
])
def test_malformed_nested_fields_do_not_escape_as_python_exception(changes):
    result = calculate([item(**changes)], ANALYSIS)
    assert result.status == 'error'
    assert result.error.code == 'INVALID_ITEM'
    assert all(value is None for value in result.nutrients.values())


@pytest.mark.parametrize('value,weight,old,new', [
    ('1', '123.445', '1.2344', '1.23'), ('1', '123.455', '1.2346', '1.23'),
    ('1', '123.5', '1.2350', '1.24'), ('1', '123.496', '1.2350', '1.23'),
    ('25', '250', '62.5000', '62.50'), ('0', '100', '0.0000', '0.00'),
])
def test_authorized_portion_golden(value, weight, old, new):
    for policy, expected in [(LEGACY, old), (ANALYSIS, new)]:
        result = calculate([item(value, weight)], policy)
        assert result.status == 'ready'
        assert result.nutrients['energy_kcal'] == expected
        assert result.versions == policy


def test_final_once_after_manifest_order_sum_and_not_old_result():
    result = calculate([item('0.0049'), item('0.0049', item_ref='item-2')], ANALYSIS)
    assert result.nutrients['energy_kcal'] == '0.01'
    raw = item('1', '123.496')
    assert calculate([raw], LEGACY).nutrients['energy_kcal'] == '1.2350'
    assert calculate([raw], ANALYSIS).nutrients['energy_kcal'] == '1.23'
    assert calculate([item('1.2350')], ANALYSIS).nutrients['energy_kcal'] == '1.24'


@pytest.mark.parametrize('basis,quantity,expected', [
    (Basis('per_serving', '1', 'serving'), Quantity('2.5', 'serving'), '25.00'),
    (Basis('batch', '500', 'g'), Quantity('125', 'g'), '2.50'),
    (Basis('actual_portion', '250', 'g'), Quantity('125', 'g'), '5.00'),
    (Basis('actual_portion', '2', 'piece'), Quantity('1', 'piece'), '5.00'),
    (Basis('batch', '500', 'ml'), Quantity('250', 'ml'), '5.00'),
])
def test_explicit_same_unit_basis_spec(basis, quantity, expected):
    result = calculate([item('10', basis=basis, quantity=quantity)], ANALYSIS)
    assert result.status == 'ready'
    assert result.nutrients['energy_kcal'] == expected


def test_unquantized_unit_conversion_and_traceable_density():
    data = item('0', quantity=Quantity('250', 'ml'),
                density=Density('0.8', 'food-1', 'density-source', 'v1'))
    data.nutrients['energy_kcal'] = Nutrient('418.4', 'kJ')
    data.nutrients['sodium_mg'] = Nutrient('0.001', 'g')
    result = calculate([data], ANALYSIS)
    assert result.status == 'ready'
    assert result.nutrients['energy_kcal'] == '200.00'
    assert result.nutrients['sodium_mg'] == '2.00'


@pytest.mark.parametrize('change,missing', [
    ({'quantity': Quantity(None, 'g')}, 'items.0.quantity.value'),
    ({'quantity': Quantity('100', None)}, 'items.0.quantity.unit'),
    ({'basis': Basis('unspecified', None, None)}, 'items.0.basis'),
    ({'basis': Basis('batch', None, 'g')}, 'items.0.basis.quantity'),
    ({'quantity': Quantity('100', 'ml')}, 'items.0.quantity.density'),
])
def test_missing_inputs_never_become_zero(change, missing):
    result = calculate([item(**change)], ANALYSIS)
    assert result.status == 'needs_input'
    assert missing in result.missing_fields
    assert all(v is None for v in result.nutrients.values())


def test_unknown_in_any_required_item_keeps_total_null_but_zero_known():
    data = item('0')
    data.nutrients['fiber_g'] = Nutrient(None, 'g')
    result = calculate([item('1'), data], ANALYSIS)
    assert result.status == 'needs_input'
    assert result.nutrients['fiber_g'] is None
    assert result.nutrients['energy_kcal'] == '1.00'
    assert 'items.1.nutrients.fiber_g' in result.missing_fields


@pytest.mark.parametrize('raw', [None, True, False, 1, 1.2, '-1', '+1', '1e2',
    'NaN', 'Infinity', '1 ', ' 1', '1\n', '1.', '.1', ''])
def test_raw_decimal_invalid(raw):
    with pytest.raises(NutritionError) as exc:
        parse_decimal(raw, 'field')
    assert exc.value.detail.code == 'INVALID_DECIMAL_INPUT'
    assert exc.value.detail.field == 'field'


@pytest.mark.parametrize('raw', ['100000000000000', '1.000000001', '0' * 15])
def test_raw_decimal_out_of_range_not_truncated(raw):
    with pytest.raises(NutritionError) as exc:
        parse_decimal(raw, 'field')
    assert exc.value.detail.code == 'CALCULATION_OUT_OF_RANGE'


@pytest.mark.parametrize('value', ['99999999999999.99999999', '00001.23000000'])
def test_raw_strings_retained_and_result_snapshot_detached(value):
    data = item(value)
    result = calculate([data], ANALYSIS)
    assert result.status == 'ready'
    assert result.raw_items[0]['nutrients']['energy_kcal']['value'] == value
    data.nutrients['energy_kcal'] = Nutrient('0', 'kcal')
    assert result.raw_items[0]['nutrients']['energy_kcal']['value'] == value


@pytest.mark.parametrize('change,code', [
    ({'basis': Basis('per_100g', '0', 'g')}, 'INVALID_BASIS'),
    ({'basis': Basis('per_100g', '99', 'g')}, 'INVALID_BASIS'),
    ({'basis': Basis('per_serving', '2', 'serving')}, 'INVALID_BASIS'),
    ({'basis': Basis('per_100ml', '100', 'ml')}, 'INVALID_BASIS'),
    ({'quantity': Quantity('1', 'piece')}, 'UNIT_NOT_SUPPORTED'),
    ({'quantity': Quantity('1', 'serving')}, 'UNIT_NOT_SUPPORTED'),
    ({'quantity': Quantity('1', 'kg')}, 'UNIT_NOT_SUPPORTED'),
    ({'quantity': Quantity('0', 'g')}, 'INVALID_DECIMAL_INPUT'),
    ({'quantity': Quantity('1000000001', 'g')}, 'CALCULATION_OUT_OF_RANGE'),
    ({'quantity': Quantity('1', 'ml'), 'density': Density('1', 'other-food', 'src', '1')}, 'INVALID_DENSITY_REFERENCE'),
])
def test_invalid_basis_unit_and_density(change, code):
    result = calculate([item(**change)], ANALYSIS)
    assert result.status == 'error'
    assert result.error.code == code
    assert all(v is None for v in result.nutrients.values())


@pytest.mark.parametrize('count', [0, 101])
def test_item_count(count):
    assert calculate([item()] * count, ANALYSIS).error.code == 'INVALID_ITEM_COUNT'


@pytest.mark.parametrize('versions', [
    Versions('', '', ''), Versions('latest', '', ''),
    Versions(ANALYSIS.calculation_version, LEGACY.rounding_version, ANALYSIS.display_version),
    Versions(ANALYSIS.calculation_version, ANALYSIS.rounding_version, LEGACY.display_version),
    None,
])
def test_exact_version_tuple_required(versions):
    assert calculate([item()], versions).error.code == 'POLICY_VERSION_MISMATCH'


def test_caller_context_traps_flags_precision_and_rounding_are_isolated():
    with localcontext() as caller:
        caller.prec = 2
        caller.rounding = ROUND_DOWN
        caller.traps[Inexact] = True
        caller.Emax = 1
        before = (caller.prec, caller.rounding, dict(caller.flags), dict(caller.traps), caller.Emax)
        assert calculate([item('1', '123.496')], ANALYSIS).nutrients['energy_kcal'] == '1.23'
        assert kj_to_kcal('100') == '23.9006'
        assert before == (caller.prec, caller.rounding, dict(caller.flags), dict(caller.traps), caller.Emax)


def test_maximum_batch_range_and_over_legacy_result_representation():
    result = calculate([item('99999999999999.99999999', '1000000000')] * 100, ANALYSIS)
    assert result.status == 'ready'
    assert result.nutrients['energy_kcal'] == '99999999999999999999990.00'
    assert len(result.nutrients['energy_kcal'].split('.')[0]) > 14


def test_manifest_sequence_is_preserved():
    values = [item('99999999999999', '1000000000'), item('0.00000001', '0.00000001'), item('1')]
    result = calculate(values, ANALYSIS)
    assert result.status == 'ready'
    assert [v['nutrients']['energy_kcal']['value'] for v in result.raw_items] == ['99999999999999', '0.00000001', '1']
    assert result.nutrients['energy_kcal'] == '999999999999990000001.00'


@pytest.mark.parametrize('value', [None, {}, 'wrong', item(nutrients={'energy_kcal': '1'})])
def test_input_container_shape_is_explicit_error(value):
    result = calculate([value], ANALYSIS)
    assert result.status == 'error' and result.error.code == 'INVALID_ITEM'


def test_missing_and_unknown_nutrient_fields():
    data = item()
    del data.nutrients['fiber_g']
    result = calculate([data], ANALYSIS)
    assert result.nutrients['fiber_g'] is None
    assert 'items.0.nutrients.fiber_g' in result.missing_fields
    data.nutrients['carbohydrate_g'] = Nutrient('1', 'g')
    assert calculate([data], ANALYSIS).error.code == 'INVALID_NUTRIENT'


@pytest.mark.parametrize('source,version', [('', '1'), ('source', '')])
def test_density_requires_traceable_source(source, version):
    result = calculate([item(quantity=Quantity('100', 'ml'),
                             density=Density('1', 'food-1', source, version))], ANALYSIS)
    assert result.error.code == 'INVALID_DENSITY_REFERENCE'


def test_conversion_then_portion_then_one_final_quantization():
    data = item('0', weight='1000000')
    data.nutrients['energy_kcal'] = Nutrient('1', 'kJ')
    assert calculate([data], ANALYSIS).nutrients['energy_kcal'] == '2390.06'


@pytest.mark.parametrize('versions', [ANALYSIS, LEGACY])
def test_failure_has_no_partial_totals(versions):
    bad = item()
    bad.nutrients['sodium_mg'] = Nutrient('1e2', 'mg')
    result = calculate([item(), bad], versions)
    assert result.status == 'error'
    assert all(v is None for v in result.nutrients.values())
    assert result.error.field == 'items.1.nutrients.sodium_mg'


def test_result_version_must_match_expected_manifest_policy():
    from fridge_nutrition import verify_versions
    result = calculate([item()], ANALYSIS)
    verify_versions(result.versions, ANALYSIS)
    with pytest.raises(NutritionError) as exc:
        verify_versions(result.versions, LEGACY)
    assert exc.value.detail.code == 'POLICY_VERSION_MISMATCH'
