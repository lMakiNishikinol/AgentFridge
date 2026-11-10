"""真实旧函数兼容：直接调用共同基线kj_to_kcal；不是T06份量执行器验证。"""
from decimal import Context, ROUND_HALF_EVEN, localcontext

import pytest
from pydantic import ValidationError
from fridge_bridge.lifecycle import kj_to_kcal as original
from fridge_nutrition import NutritionError, kj_to_kcal


@pytest.mark.parametrize('raw,expected', [
    ('0', '0.0000'), ('1', '0.2390'), ('4.184', '1.0000'),
    ('418.4', '100.0000'), ('100', '23.9006'), ('0.0001', '0.0000'),
    ('99999999999999.9999', '23900573613766.7304'), ('0004.1840', '1.0000'),
])
def test_real_old_helper_golden(raw, expected):
    with localcontext(Context(prec=28, rounding=ROUND_HALF_EVEN)):
        assert original(raw) == expected
    assert kj_to_kcal(raw) == expected


@pytest.mark.parametrize('raw', [None, True, False, 1, 1.0, '-1', '1e3', 'NaN',
    'Infinity', '1.00001', '100000000000000', ' 1 ', '1\n', '', '.1', '1.', '+1'])
def test_real_old_helper_rejection_domain(raw):
    with pytest.raises(ValidationError):
        original(raw)
    with pytest.raises(NutritionError) as exc:
        kj_to_kcal(raw)
    assert exc.value.detail.code == 'INVALID_DECIMAL_INPUT'
