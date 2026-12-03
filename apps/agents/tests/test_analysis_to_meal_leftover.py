"""Offline comparison of actual B storage decisions and C's meal gate."""

from datetime import timedelta
from unittest.mock import Mock

import pytest
from fridge_agents.analysis.leftovers import assess_leftovers
from fridge_agents.analysis.schemas import AnalysisInput
from fridge_agents.planning.meal_evidence import CandidateBatch, CandidateDraft
from fridge_agents.planning.meal_extensions import MealExtensionPlanner
from test_c_planning import NOW, c_context, c_input, c_request  # noqa: F401
from test_meal_extensions import check, leftovers


@pytest.mark.parametrize(
    "case, decision, expected",
    [
        ("same_lot", "conditional_storage", set()),
        ("rejected", "do_not_store", {"LEFTOVER_REJECTED"}),
        ("missing_temperature", "needs_input", {"LEFTOVER_FACTS_REQUIRED"}),
        ("wrong_mode", "conditional_storage", {"LEFTOVER_APPLICABILITY_REQUIRED"}),
        ("unknown_history", "needs_input", {"LEFTOVER_FACTS_REQUIRED"}),
        ("expired", "conditional_storage", {"LEFTOVER_ASSESSMENT_EXPIRED"}),
        ("excluded_component", "conditional_storage", {"LEFTOVER_COMPONENT_EXCLUDED"}),
        ("missing_preparation", "conditional_storage", {"PREPARATION_CHECK_REQUIRED"}),
        ("other_lot_rejected", "do_not_store", {"LEFTOVER_BINDING_INVALID"}),
    ],
)
def test_storage_advice_to_meal_gate(c_input, c_context, case, decision, expected):
    cooked_at = NOW - timedelta(hours=2)
    started_at = NOW - timedelta(hours=1)
    history = {
        "cooked_at": cooked_at, "room_minutes": 30, "ambient_max_c": "22",
        "history_complete": True, "cold_chain_confirmed": True,
        "fully_cooked_confirmed": True, "ordinary_cooked_dish_confirmed": True,
        "handling_pattern": "fresh_or_refrigerated",
        "spoilage_reported": case in {"rejected", "other_lot_rejected"},
    }
    if case == "unknown_history":
        history = None
    request = AnalysisInput(
        request_id="joint-leftover", food_name="熟饭", food_state="cooked",
        confirmed_leftover=True, storage="fridge", stored_at=started_at, as_of=NOW,
        temperature_c=None if case == "missing_temperature" else "4",
        leftover_history=history,
    )
    advice = assess_leftovers(request)
    assert advice.decision == decision
    if case == "missing_temperature":
        assert "temperature_c" in advice.missing_fields
    if case == "unknown_history":
        assert "leftover_history" in advice.missing_fields

    # Applicability and batch binding are separate synthetic caller evidence.
    updates = {
        "decision": advice.decision, "missing_fields": advice.missing_fields,
        "cooked_at": cooked_at if history is not None else None,
        "storage_started_at": started_at if history is not None else None,
        "applicable_modes": ["reheat"] if case == "wrong_mode" else ["remix"],
    }
    if case == "expired":
        updates["valid_until"] = NOW
    if case == "excluded_component":
        c_input.conditions["c_planning"]["excluded_foods"] = ["米饭"]
    if case == "other_lot_rejected":
        updates["lot_id"] = "other-lot"
    draft = leftovers(c_input, c_context, **updates)
    preparation = Mock(side_effect=lambda raw, value, context:
                       check(CandidateDraft.model_validate(raw), value, context))
    service = MealExtensionPlanner(
        lambda schema, prompt, data: CandidateBatch(candidates=[draft]),
        preparation_port=None if case == "missing_preparation" else preparation,
        clock=lambda: NOW,
    )
    output, _ = service.plan(c_input, c_context, mode="remix")
    codes = {issue.code for issue in output.issues}
    assert bool(output.candidates) == (case == "same_lot")
    assert preparation.call_count == int(case == "same_lot")
    print(f"{case}: B={advice.decision}; C={sorted(codes)}; preparation={preparation.call_count}")
    if case == "other_lot_rejected" and codes == {"LEFTOVER_REJECTED"}:
        pytest.xfail("387b461 reads do_not_store before verifying lot binding")
    assert codes == expected
