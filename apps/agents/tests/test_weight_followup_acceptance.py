"""Offline acceptance of the item-scoped weight follow-up caller."""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from fridge_agents.analysis.graph import build_analysis_agent
from fridge_agents.analysis.schemas import AnalysisInput, Catalog
from fridge_agents.analysis.tools import build_catalog_tools
from fridge_agents.analysis.weight_followup import ItemScope, WeightAnswer, WeightFollowup
from fridge_agents.orchestration.tools import build_orchestration_tools


@pytest.fixture
def pending_items():
    bundle = Path(__file__).resolve().parents[1] / "examples/food_analysis_joint"
    raw = json.loads((bundle / "input.json").read_text(encoding="utf-8"))
    catalog = Catalog.model_validate_json((bundle / "catalog.json").read_text(encoding="utf-8"))
    agent = Mock(wraps=build_analysis_agent(build_catalog_tools(catalog)))
    analyze = build_orchestration_tools(Mock(), agent).analyze

    def recalculate(scope, request):
        return analyze.invoke({"request": request.model_dump(mode="json")})

    flows = []
    for index in range(2):
        scope = ItemScope("synthetic-task", index, 1)
        request = AnalysisInput.model_validate(
            raw | {"request_id": f"synthetic-item-{index}", "weight_g": None}
        )
        initial = recalculate(scope, request)
        flows.append((WeightFollowup(scope, request, initial), request, initial))
    return flows, Mock(side_effect=recalculate), agent


def test_weight_reply_recalculates_only_the_bound_item(pending_items):
    ((current, request, _), (sibling, _, _)), recalculate, agent = pending_items
    answer = WeightAnswer(status="provided", weight_g="180")
    assert current.status == sibling.status == "waiting_for_weight"
    assert current.question
    result = current.submit(current.scope, "reply-1", answer, recalculate)
    recalculate.assert_called_once_with(current.scope, request.model_copy(update={"weight_g": answer.weight_g}))
    assert current.status == "recalculated"
    assert result.status == "ready"
    assert result.model_dump(mode="json")["nutrition_for_weight"]["energy_kcal"] == "180.00"
    assert request.weight_g is None
    assert sibling.status == "waiting_for_weight"
    assert current.submit(current.scope, "reply-1", answer, recalculate) == result
    assert recalculate.call_count == 1
    assert agent.invoke.call_count == 3  # Two initial items and one recalculation.


def test_unknown_ends_only_current_round_and_preserves_result(pending_items):
    ((current, _, initial), (sibling, _, _)), recalculate, agent = pending_items
    answer = WeightAnswer(status="unknown")
    result = current.submit(current.scope, "reply-unknown", answer, recalculate)
    assert current.status == "ended_weight_unknown"
    assert result == initial
    assert result.status == "needs_input" and "weight_g" in result.missing_fields
    assert result.weight_g is None and result.nutrition_for_weight is None
    assert result.nutrition_per_100g is not None
    assert sibling.status == "waiting_for_weight"
    assert current.submit(current.scope, "reply-unknown", answer, recalculate) == result
    with pytest.raises(ValueError, match="already closed"):
        current.submit(current.scope, "new-reply", WeightAnswer(status="provided", weight_g="180"), recalculate)
    recalculate.assert_not_called()
    assert agent.invoke.call_count == 2


@pytest.mark.parametrize("scope", [ItemScope("synthetic-task", 1, 1),
                                  ItemScope("synthetic-task", 0, 2),
                                  ItemScope("different-task", 0, 1)])
def test_wrong_scope_does_not_consume_the_round(pending_items, scope):
    ((current, _, _), _), recalculate, agent = pending_items
    with pytest.raises(ValueError, match="does not match"):
        current.submit(scope, "reply-1", WeightAnswer(status="provided", weight_g="180"), recalculate)
    assert current.status == "waiting_for_weight"
    recalculate.assert_not_called()
    assert agent.invoke.call_count == 2
