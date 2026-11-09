from decimal import Decimal

import pytest
from langchain.tools import tool

from fridge_agents.analysis.graph import build_analysis_agent
from fridge_agents.analysis.schemas import AnalysisInput, Catalog
from fridge_agents.analysis.tools import AnalysisTools, build_catalog_tools, load_catalog


def invoke(catalog, value):
    return build_analysis_agent(build_catalog_tools(catalog)).invoke({"input": value})["result"]


def test_decimal_calculation_preserves_missing_and_zero(fixture_catalog, analysis_input):
    result = invoke(fixture_catalog, analysis_input)
    assert result.mode == "fixture"
    assert result.nutrition_for_weight.energy_kcal == Decimal("250.00")
    assert result.nutrition_for_weight.fat_g == Decimal("0.00")
    assert result.nutrition_for_weight.fiber_g is None
    assert "nutrition.fiber_g" in result.missing_fields
    assert result.nutrition_sources[0].source_id == "fixture_nutrition"


def test_no_weight_does_not_assume_grams(fixture_catalog, analysis_input):
    analysis_input["weight_g"] = None
    result = invoke(fixture_catalog, analysis_input)
    assert result.nutrition_per_100g is not None
    assert result.nutrition_for_weight is None
    assert "weight_g" in result.missing_fields


def test_no_reference_does_not_invent_data(analysis_input):
    result = invoke(Catalog(), analysis_input)
    assert result.nutrition_per_100g is None
    assert result.storage_advice.recommended_use_by_max is None
    assert {"nutrition_reference", "storage_reference"} <= set(result.missing_fields)


def test_no_food_state_does_not_choose_raw(fixture_catalog, analysis_input):
    analysis_input["food_state"] = None
    assert invoke(fixture_catalog, analysis_input).nutrition_per_100g is None


def test_ambiguous_nutrition_requires_selection(fixture_catalog, analysis_input):
    second = fixture_catalog.nutrition[0].model_copy(update={"record_id": "other"})
    fixture_catalog.nutrition.append(second)
    result = invoke(fixture_catalog, analysis_input)
    assert result.nutrition_per_100g is None
    assert "nutrition_record_id" in result.missing_fields
    analysis_input["nutrition_record_id"] = "other"
    assert invoke(fixture_catalog, analysis_input).nutrition_record_id == "other"


def test_storage_rule_requires_exact_conditions(fixture_catalog, analysis_input):
    result = invoke(fixture_catalog, analysis_input)
    assert result.storage_advice.recommended_use_by_min.isoformat() == "2026-11-10T09:00:00+08:00"
    assert result.storage_advice.recommended_use_by_max.isoformat() == "2026-11-11T09:00:00+08:00"
    analysis_input["temperature_c"] = "12"
    assert invoke(fixture_catalog, analysis_input).storage_advice.recommended_use_by_max is None


def test_missing_storage_time_does_not_use_today(fixture_catalog, analysis_input):
    analysis_input["stored_at"] = None
    result = invoke(fixture_catalog, analysis_input)
    assert result.storage_advice.recommended_use_by_max is None
    assert "stored_at" in result.missing_fields


@pytest.mark.parametrize("weight", ["0", "-1", "NaN", "Infinity"])
def test_invalid_weight_rejected(weight, fixture_catalog, analysis_input):
    analysis_input["weight_g"] = weight
    result = invoke(fixture_catalog, analysis_input)
    assert result.status == "error"
    assert result.error.code == "INVALID_INPUT"


def test_future_stored_at_rejected(fixture_catalog, analysis_input):
    analysis_input["stored_at"] = "2030-01-01T00:00:00+08:00"
    assert invoke(fixture_catalog, analysis_input).error.code == "INVALID_INPUT"


def test_label_date_requires_source(analysis_input):
    analysis_input["label_expiry_date"] = "2026-12-01"
    with pytest.raises(ValueError):
        AnalysisInput.model_validate(analysis_input)


def test_fixture_cannot_silently_be_real(workspace):
    path = workspace.root / "fixture.json"
    path.write_text('{"mode":"fixture","nutrition":[],"storage":[]}', encoding="utf-8")
    with pytest.raises(ValueError, match="测试资料"):
        load_catalog(workspace, path)


def test_tool_failure_is_distinct_from_missing(fixture_catalog, analysis_input):
    @tool
    def broken(food_name: str) -> list[dict]:
        """模拟资料工具异常。"""
        raise RuntimeError("test-secret")
    tools = build_catalog_tools(fixture_catalog)
    result = build_analysis_agent(AnalysisTools(broken, tools.storage_lookup, "fixture")).invoke({"input": analysis_input})["result"]
    assert result.error.code == "SOURCE_TOOL_FAILED"
    assert "test-secret" not in result.model_dump_json()


def test_ready_means_complete_reference_not_safety(fixture_catalog, analysis_input):
    fixture_catalog.nutrition[0].nutrients.fiber_g = Decimal("1")
    fixture_catalog.nutrition[0].nutrients.sodium_mg = Decimal("2")
    result = invoke(fixture_catalog, analysis_input)
    assert result.status == "ready"
    assert result.missing_fields == []
    assert "是否安全" in result.storage_advice.notice


def test_empty_graph_input_is_structured_error(fixture_catalog):
    result = build_analysis_agent(build_catalog_tools(fixture_catalog)).invoke({})["result"]
    assert result.error.code == "INVALID_INPUT"


def test_extreme_finite_weight_returns_error_instead_of_crashing(fixture_catalog, analysis_input):
    analysis_input["weight_g"] = "1e100"
    result = invoke(fixture_catalog, analysis_input)
    assert result.error.code == "INVALID_INPUT"


def test_overflowing_storage_window_returns_error(fixture_catalog, analysis_input):
    analysis_input["stored_at"] = "9999-12-30T09:00:00+08:00"
    analysis_input["as_of"] = "9999-12-30T10:00:00+08:00"
    result = invoke(fixture_catalog, analysis_input)
    assert result.status == "error"
    assert result.error.code == "INVALID_STORAGE_WINDOW"
    assert result.storage_advice.recommended_use_by_min is None
    assert result.storage_advice.recommended_use_by_max is None


def test_decimal_precision_is_independent_of_callers_context(fixture_catalog, analysis_input):
    from decimal import localcontext
    with localcontext() as context:
        context.prec = 2
        result = invoke(fixture_catalog, analysis_input)
    assert result.nutrition_for_weight.energy_kcal == Decimal("250.00")


def test_invalid_source_number_stops_calculation_node(fixture_catalog, analysis_input):
    fixture_catalog.nutrition[0].nutrients.energy_kcal = Decimal("1e100")
    state = build_analysis_agent(build_catalog_tools(fixture_catalog)).invoke({"input": analysis_input})
    assert state["result"].status == "error"
    assert state["result"].error.code == "INVALID_NUTRITION_CALCULATION"
    assert state["trace"][-1] == "calculate_nutrition"
