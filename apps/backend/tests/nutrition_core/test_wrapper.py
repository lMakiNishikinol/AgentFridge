"""纯算术包装，无DB fixture或真实请求。"""

from decimal import ROUND_DOWN, Inexact, localcontext

import pytest
from fridge_bridge.business import SourceRef
from fridge_nutrition import Basis, Item, Nutrient, NutritionError, Quantity
from pydantic import ValidationError

from app.integration.nutrition import estimate_portions, kj_to_kcal


def item(value="1", amount="100"):
    return Item(
        "i",
        "f",
        {
            name: Nutrient(value, unit)
            for name, unit in [
                ("energy_kcal", "kcal"),
                ("protein_g", "g"),
                ("fat_g", "g"),
                ("carbs_g", "g"),
                ("fiber_g", "g"),
                ("sodium_mg", "mg"),
            ]
        },
        Basis("per_100g", "100", "g"),
        Quantity(amount, "g"),
    )


def sources():
    return [
        SourceRef(
            source_ref="s",
            kind="database",
            title="synthetic",
            version="1",
            observed_at="2026-11-10T00:00:00Z",
        )
    ]


@pytest.mark.parametrize(
    "value,expected",
    [
        ("1", "0.2390"),
        ("4.184", "1.0000"),
        ("418.4", "100.0000"),
        ("100", "23.9006"),
        ("0.0001", "0.0000"),
    ],
)
def test_old_golden(value, expected):
    assert kj_to_kcal(value) == expected


@pytest.mark.parametrize(
    "bad", [True, 1, 1.0, "-1", "1e3", "NaN", "Infinity", "1.00001", "100000000000000"]
)
def test_old_input_domain(bad):
    with pytest.raises((ValidationError, NutritionError)):
        estimate_portions([item(bad)], sources())


def test_final_portion_and_fiber_retained():
    result = estimate_portions([item("2", "250")], sources())
    assert result.public_result.nutrients.carbs_g == "5.0000"
    assert result.calculation.nutrients["fiber_g"] == "5.0000"
    assert result.public_result.basis.kind == "actual_portion"


def test_once_rounding_and_context_isolation():
    with localcontext() as ctx:
        ctx.prec = 3
        ctx.rounding = ROUND_DOWN
        ctx.traps[Inexact] = True
        result = estimate_portions([item("0.0001", "50"), item("0.0001", "50")], sources())
    assert result.public_result.nutrients.energy_kcal == "0.0001"


def test_missing_and_zero():
    result = estimate_portions([item(None)], sources())
    assert result.public_result.nutrients.energy_kcal is None
    assert result.public_result.missing_fields
    assert estimate_portions([item("0")], sources()).public_result.nutrients.energy_kcal == "0.0000"


def test_public_output_overflow_rejected():
    with pytest.raises(ValidationError):
        estimate_portions([item("99999999999999", "1000")], sources())


def test_actual_portion_not_multiplied_again():
    original = item("20", "250")
    from dataclasses import replace

    final = replace(original, basis=Basis("actual_portion", "250", "g"))
    assert estimate_portions([final], sources()).public_result.nutrients.energy_kcal == "20.0000"


@pytest.mark.parametrize("bad", [None, {}, True])
def test_invalid_item_shape_is_domain_error(bad):
    with pytest.raises(NutritionError) as exc:
        estimate_portions([bad], sources())
    assert exc.value.detail.code == "INVALID_ITEM"


@pytest.mark.parametrize("count", [31, 100])
def test_public_batch_does_not_report_unsupported_fiber_gaps(count):
    from dataclasses import replace

    original = item()
    without_fiber = replace(
        original,
        nutrients={name: value for name, value in original.nutrients.items() if name != "fiber_g"},
    )
    result = estimate_portions([without_fiber] * count, sources())
    assert result.public_result.nutrients.energy_kcal == f"{count}.0000"
    assert result.public_result.missing_fields == []
    assert len(result.calculation.missing_fields) == count
    assert all(path.endswith(".fiber_g") for path in result.calculation.missing_fields)


def test_many_unknown_nutrients_project_public_gaps_without_losing_details():
    result = estimate_portions([item(None)] * 100, sources())
    assert set(result.public_result.missing_fields) == {
        f"nutrition.{name}" for name in type(result.public_result.nutrients).model_fields
    }
    assert all(value is None for value in result.public_result.nutrients.model_dump().values())
    assert len(result.calculation.missing_fields) == 600


def test_unknown_batch_quantities_preserve_projected_input_gap():
    result = estimate_portions([item(amount=None)] * 100, sources())
    assert "items.quantity.value" in result.public_result.missing_fields
    assert len(result.public_result.missing_fields) == 6
    assert len(result.calculation.missing_fields) == 100
