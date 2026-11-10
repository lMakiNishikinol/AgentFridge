"""②专属回归：合成输入和工具，不联网，不调用收费模型。"""

import copy
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from langchain.tools import tool

from fridge_agents.analysis.graph import build_analysis_agent
from fridge_agents.analysis.leftovers import assess_leftovers
from fridge_agents.analysis.schemas import AnalysisInput, Catalog
from fridge_agents.analysis.tools import AnalysisTools, build_catalog_tools


@pytest.fixture
def leftover():
    return {
        "request_id": "hardening-synthetic", "food_name": "番茄炒蛋", "food_state": "cooked",
        "confirmed_leftover": True, "storage": "fridge", "temperature_c": "4",
        "as_of": "2026-11-08T19:00:00+08:00",
        "leftover_history": {
            "cooked_at": "2026-11-08T18:00:00+08:00", "room_minutes": 30,
            "ambient_max_c": "25", "history_complete": True, "cold_chain_confirmed": True,
            "fully_cooked_confirmed": True, "ordinary_cooked_dish_confirmed": True,
            "spoilage_reported": False, "handling_pattern": "fresh_or_refrigerated",
        },
    }


def assess(value):
    return assess_leftovers(AnalysisInput.model_validate(value))


def make_old(value):
    value["leftover_history"]["cooked_at"] = "2026-11-04T18:00:00+08:00"


@pytest.mark.parametrize("field", ["room_minutes", "ambient_max_c", "cold_chain_confirmed", "spoilage_reported"])
def test_expired_applicable_history_is_not_hidden_by_missing_detail(leftover, field):
    make_old(leftover)
    leftover["leftover_history"][field] = None
    result = assess(leftover)
    assert result.decision == "do_not_store"
    assert result.recommended_use_by_max is None


@pytest.mark.parametrize("field", ["storage", "temperature_c"])
def test_expired_applicable_history_is_not_hidden_by_missing_target(leftover, field):
    make_old(leftover)
    leftover[field] = None
    assert assess(leftover).decision == "do_not_store"


@pytest.mark.parametrize("field,value", [
    ("ordinary_cooked_dish_confirmed", False), ("ordinary_cooked_dish_confirmed", None),
    ("fully_cooked_confirmed", False), ("fully_cooked_confirmed", None),
    ("history_complete", False), ("history_complete", None),
    ("handling_pattern", "other"), ("handling_pattern", None),
    ("cooked_at", None),
])
def test_old_age_does_not_bypass_scope_and_history(leftover, field, value):
    make_old(leftover)
    leftover["leftover_history"][field] = value
    assert assess(leftover).decision == "needs_input"


@pytest.mark.parametrize("state", [None, "raw", "packaged"])
def test_old_age_does_not_apply_to_unconfirmed_cooked_state(leftover, state):
    make_old(leftover)
    leftover["food_state"] = state
    assert assess(leftover).decision == "needs_input"


@pytest.mark.parametrize("offset,decision", [(-1, "needs_input"), (0, "do_not_store"), (1, "do_not_store")])
def test_existing_four_day_boundary_with_missing_ambient(leftover, offset, decision):
    cooked = datetime.fromisoformat(leftover["leftover_history"]["cooked_at"])
    leftover["as_of"] = (cooked + timedelta(days=4, seconds=offset)).isoformat()
    leftover["leftover_history"]["ambient_max_c"] = None
    assert assess(leftover).decision == decision


@pytest.mark.parametrize("storage,temperature", [("fridge", "4"), ("freezer", "-18")])
def test_complex_freeze_thaw_history_never_gets_refrigerator_window(leftover, storage, temperature):
    make_old(leftover)
    leftover.update(storage=storage, temperature_c=temperature)
    leftover["leftover_history"]["handling_pattern"] = "other"
    result = assess(leftover)
    assert result.decision == "needs_input"
    assert result.recommended_use_by_min is None and result.recommended_use_by_max is None


def add_label(value, date):
    value["label_expiry_date"] = date
    value["label_source"] = {
        "source_id": "synthetic-label", "title": "合成包装证据，仅用于测试",
        "url": "https://example.invalid/label", "version": "fixture-1",
    }


@pytest.mark.parametrize("date", ["2026-11-09", "2026-11-12", "2026-12-01"])
def test_label_and_rule_window_remain_separate(leftover, date):
    add_label(leftover, date)
    original = copy.deepcopy(leftover)
    result = build_analysis_agent(build_catalog_tools(Catalog(mode="fixture"))).invoke({"input": leftover})["result"]
    assert result.storage_advice.label_expiry_date.isoformat() == date
    assert result.storage_advice.sources[0].source_id == "synthetic-label"
    assert result.storage_advice.recommended_use_by_max is None
    assert result.leftover_advice.recommended_use_by_max.isoformat() == "2026-11-12T18:00:00+08:00"
    assert leftover == original


@pytest.mark.parametrize("broken_tool", ["nutrition", "storage"])
def test_spoilage_and_label_survive_source_failure(leftover, broken_tool):
    @tool
    def broken(food_name: str) -> list[dict]:
        """模拟资料错误，原始详情不得进入结果。"""
        raise RuntimeError("synthetic-secret")

    leftover["leftover_history"] = {"spoilage_reported": True}
    add_label(leftover, "2026-12-01")
    tools = build_catalog_tools(Catalog(mode="fixture"))
    tools = AnalysisTools(broken if broken_tool == "nutrition" else tools.nutrition_lookup,
                          broken if broken_tool == "storage" else tools.storage_lookup, "fixture")
    result = build_analysis_agent(tools).invoke({"input": leftover})["result"]
    assert result.status == "error" and result.error.code == "SOURCE_TOOL_FAILED"
    assert result.leftover_advice.decision == "do_not_store"
    assert result.storage_advice.label_expiry_date.isoformat() == "2026-12-01"
    assert result.storage_advice.sources[0].source_id == "synthetic-label"
    assert result.nutrition_for_weight is None
    assert "synthetic-secret" not in result.model_dump_json()


def test_spoilage_survives_nutrition_calculation_failure(leftover, fixture_catalog):
    leftover.update(food_name="茄子", weight_g="250")
    leftover["leftover_history"] = {"spoilage_reported": True}
    fixture_catalog.nutrition[0].food_state = "cooked"
    fixture_catalog.nutrition[0].nutrients.energy_kcal = Decimal("1e100")
    result = build_analysis_agent(build_catalog_tools(fixture_catalog)).invoke({"input": leftover})["result"]
    assert result.status == "error" and result.error.code == "INVALID_NUTRITION_CALCULATION"
    assert result.leftover_advice.decision == "do_not_store"


class ForbiddenRag:
    mode = "fixture"

    def invoke(self, query):
        pytest.fail("确定性拒绝或缺少保存条件时不得调用 RAG")


@pytest.mark.parametrize("case", ["spoilage", "expired", "missing", "special", "complex"])
def test_rag_cannot_override_deterministic_storage(leftover, case):
    if case == "spoilage":
        leftover["leftover_history"] = {"spoilage_reported": True}
    elif case == "expired":
        make_old(leftover)
        leftover["leftover_history"]["ambient_max_c"] = None
    elif case == "missing":
        leftover["leftover_history"]["room_minutes"] = None
    elif case == "special":
        leftover["leftover_history"]["ordinary_cooked_dish_confirmed"] = False
    else:
        leftover["leftover_history"]["handling_pattern"] = "other"
    result = build_analysis_agent(build_catalog_tools(Catalog(mode="fixture")), ForbiddenRag()).invoke({"input": leftover})["result"]
    assert result.status == "needs_input"
    assert result.leftover_advice.decision == ("do_not_store" if case in {"spoilage", "expired"} else "needs_input")
    assert result.rag is None
    assert "nutrition_reference" in result.missing_fields


def test_invalid_history_still_stops_at_validation(leftover):
    leftover["leftover_history"].update(spoilage_reported=True, cooked_at="2030-01-01T00:00:00+08:00")
    state = build_analysis_agent(build_catalog_tools(Catalog(mode="fixture")), ForbiddenRag()).invoke({"input": leftover})
    assert state["result"].error.code == "INVALID_INPUT"
    assert state["result"].leftover_advice is None
    assert state["trace"] == ["check_input"]


def test_ready_is_completion_not_permission_to_store(leftover, fixture_catalog):
    leftover.update(food_name="茄子", weight_g="250")
    leftover["leftover_history"] = {"spoilage_reported": True}
    fixture_catalog.nutrition[0].food_state = "cooked"
    fixture_catalog.nutrition[0].nutrients.fiber_g = Decimal("1")
    fixture_catalog.nutrition[0].nutrients.sodium_mg = Decimal("2")
    result = build_analysis_agent(build_catalog_tools(fixture_catalog), ForbiddenRag()).invoke({"input": leftover})["result"]
    assert result.status == "ready" and not result.missing_fields
    assert result.leftover_advice.decision == "do_not_store"
    assert result.leftover_advice.policy_version == "household-leftovers-2"
    assert result.nutrition_for_weight.energy_kcal == Decimal("250.00")
    assert result.rag is None


def test_rag_failure_preserves_window_and_label(leftover):
    from fridge_agents.analysis.rag.schemas import RagResult
    from fridge_agents.errors import AgentError

    class BrokenRag:
        mode = "fixture"

        def invoke(self, query):
            return RagResult(mode="fixture", status="error", embedding_model="synthetic",
                             error=AgentError(code="AUTH_FAILED", message="模拟认证失败"))

    add_label(leftover, "2026-11-09")
    result = build_analysis_agent(build_catalog_tools(Catalog(mode="fixture")), BrokenRag()).invoke({"input": leftover})["result"]
    assert result.status == "error" and result.error.code == "AUTH_FAILED"
    assert result.leftover_advice.decision == "conditional_storage"
    assert result.leftover_advice.recommended_use_by_max.isoformat() == "2026-11-12T18:00:00+08:00"
    assert result.storage_advice.label_expiry_date.isoformat() == "2026-11-09"


def test_missing_leftover_confirmation_does_not_run_leftover_rules(leftover):
    del leftover["confirmed_leftover"]
    del leftover["leftover_history"]
    result = build_analysis_agent(build_catalog_tools(Catalog(mode="fixture"))).invoke({"input": leftover})["result"]
    assert result.leftover_advice is None
    assert result.status == "needs_input"
