"""Offline acceptance of the item-scoped weight follow-up caller."""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event, Lock
from unittest.mock import Mock

import pytest

from fridge_agents.analysis.graph import build_analysis_agent
from fridge_agents.analysis.schemas import AnalysisInput, Catalog
from fridge_agents.analysis.tools import build_catalog_tools
from fridge_agents.analysis.weight_execution import (
    WeightExecutionClaim,
    WeightExecutionPending,
    submit_analysis_reply,
    submit_weight_reply,
)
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


@pytest.fixture
def checkpoint_type():
    from fridge_agents.analysis import weight_followup

    if not hasattr(weight_followup, "WeightCheckpoint"):
        pytest.skip("requires the checkpoint implementation in the source worktree")
    return weight_followup.WeightCheckpoint


@pytest.mark.parametrize("answer", [WeightAnswer(status="provided", weight_g="180"),
                                   WeightAnswer(status="unknown")], ids=["provided", "unknown"])
def test_checkpoint_roundtrip_then_replay(pending_items, checkpoint_type, answer):
    ((current, request, initial), (sibling, _, _)), recalculate, agent = pending_items
    pending = checkpoint_type.model_validate_json(current.checkpoint().model_dump_json())
    restored = WeightFollowup.restore(pending, current.scope)
    assert restored.status == "waiting_for_weight"
    final = restored.submit(current.scope, "reply-1", answer, recalculate)
    if answer.status == "provided":
        recalculate.assert_called_once_with(
            current.scope, request.model_copy(update={"weight_g": answer.weight_g})
        )
        assert restored.status == "recalculated"
        assert final.model_dump(mode="json")["nutrition_for_weight"]["energy_kcal"] == "180.00"
    else:
        recalculate.assert_not_called()
        assert restored.status == "ended_weight_unknown"
        assert final == initial
        assert final.status == "needs_input" and "weight_g" in final.missing_fields

    complete = checkpoint_type.model_validate_json(restored.checkpoint().model_dump_json())
    resumed = WeightFollowup.restore(complete, current.scope)
    callback = Mock(side_effect=AssertionError("completed checkpoint must not recalculate"))
    assert resumed.status == restored.status
    assert resumed.submit(current.scope, "reply-1", answer, callback) == final
    with pytest.raises(ValueError, match="already closed"):
        resumed.submit(current.scope, "reply-1", WeightAnswer(status="provided", weight_g="200"), callback)
    callback.assert_not_called()
    assert sibling.status == "waiting_for_weight"
    assert agent.invoke.call_count == 2 + int(answer.status == "provided")


@pytest.mark.parametrize("scope", [ItemScope("synthetic-task", 1, 1),
                                  ItemScope("synthetic-task", 0, 2),
                                  ItemScope("different-task", 0, 1)])
def test_checkpoint_rejects_wrong_scope(pending_items, checkpoint_type, scope):
    ((current, _, _), _), recalculate, agent = pending_items
    pending = checkpoint_type.model_validate_json(current.checkpoint().model_dump_json())
    with pytest.raises(ValueError, match="does not match"):
        WeightFollowup.restore(pending, scope)
    assert current.status == "waiting_for_weight"
    recalculate.assert_not_called()
    assert agent.invoke.call_count == 2


def test_failed_callback_leaves_reply_available_for_retry(pending_items):
    ((current, _, initial), (sibling, _, _)), recalculate, agent = pending_items
    answer = WeightAnswer(status="provided", weight_g="180")
    failed = Mock(side_effect=RuntimeError("synthetic analysis failure"))
    with pytest.raises(RuntimeError, match="synthetic analysis failure"):
        current.submit(current.scope, "reply-1", answer, failed)
    failed.assert_called_once()
    assert current.status == sibling.status == "waiting_for_weight"
    assert initial.weight_g is None
    assert agent.invoke.call_count == 2
    final = current.submit(current.scope, "reply-1", answer, recalculate)
    assert final.status == "ready"
    assert final.model_dump(mode="json")["nutrition_for_weight"]["energy_kcal"] == "180.00"
    assert current.status == "recalculated"
    recalculate.assert_called_once()


def test_restoring_pre_reply_checkpoint_repeats_unrecorded_calculation(
    pending_items, checkpoint_type,
):
    ((current, _, _), _), recalculate, agent = pending_items
    answer = WeightAnswer(status="provided", weight_g="180")
    saved_before_reply = current.checkpoint().model_dump_json()
    final = current.submit(current.scope, "reply-1", answer, recalculate)
    assert recalculate.call_count == 1

    # Simulate interruption after analysis returned and before the worker saved its receipt.
    restored = WeightFollowup.restore(
        checkpoint_type.model_validate_json(saved_before_reply), current.scope
    )
    assert restored.status == "waiting_for_weight"
    assert restored.submit(current.scope, "reply-1", answer, recalculate) == final
    assert recalculate.call_count == 2  # The pending checkpoint contains no completed receipt.
    assert agent.invoke.call_count == 4


class JournalFixture:
    """Atomic in-memory substitute for the caller's durable execution journal."""

    def __init__(self):
        self.lock = Lock()
        self.records = {}

    def claim(self, execution_id, request_digest):
        with self.lock:
            if execution_id in self.records:
                return self.records[execution_id]
            self.records[execution_id] = WeightExecutionClaim(request_digest, "in_progress")
            return WeightExecutionClaim(request_digest, "claimed")

    def complete(self, execution_id, request_digest, result):
        with self.lock:
            assert self.records[execution_id] == WeightExecutionClaim(request_digest, "in_progress")
            self.records[execution_id] = WeightExecutionClaim(request_digest, "completed", result)


def execution_callback(journal, recalculate):
    def run(execution_id, scope, request):
        assert journal.records[execution_id].state == "in_progress"
        return recalculate(scope, request)

    return run


@pytest.mark.parametrize("answer", ["冷藏", None], ids=["provided", "unknown"])
def test_storage_reply_replays_without_additional_analysis(pending_items, answer):
    ((current, request, initial), _), recalculate, _ = pending_items
    request = request.model_copy(update={"storage": None})
    initial = initial.model_copy(update={"missing_fields": ["storage"]})
    journal = JournalFixture()
    execute = execution_callback(journal, recalculate)

    def submit(field, value):
        return submit_analysis_reply(
            current.scope, "storage-reply", request, initial, field, value, execute, journal,
        )

    with pytest.raises(ValueError, match="does not match"):
        submit("opened", "已开封")
    with pytest.raises(ValueError, match="outside"):
        submit("storage", "未知地点")
    assert not journal.records
    first = submit("storage", answer)
    assert submit("storage", answer) == first
    with pytest.raises(ValueError, match="different reply or input"):
        submit("storage", "冷冻")
    if answer is None:
        assert first == initial
        recalculate.assert_not_called()
    else:
        recalculate.assert_called_once_with(
            current.scope, request.model_copy(update={"storage": "fridge"}),
        )


def test_old_pending_round_recovers_journal_result_without_recalculation(pending_items):
    ((current, request, initial), (sibling, _, _)), recalculate, agent = pending_items
    journal = JournalFixture()
    execute = execution_callback(journal, recalculate)
    answer = WeightAnswer(status="provided", weight_g="180")
    final = submit_weight_reply(current, current.scope, "reply-1", answer, execute, journal)

    restored = WeightFollowup(current.scope, request, initial)
    assert restored.status == "waiting_for_weight"
    assert submit_weight_reply(restored, current.scope, "reply-1", answer, execute, journal) == final
    assert final.model_dump(mode="json")["nutrition_for_weight"]["energy_kcal"] == "180.00"
    assert restored.status == "recalculated"
    assert sibling.status == "waiting_for_weight"
    recalculate.assert_called_once()
    assert agent.invoke.call_count == 3


@pytest.mark.parametrize("reply_id, grams", [("different-reply", "180"), ("reply-1", "200")])
def test_execution_claim_rejects_conflicting_reply_after_restore(pending_items, reply_id, grams):
    ((current, request, initial), _), recalculate, _ = pending_items
    journal = JournalFixture()
    execute = execution_callback(journal, recalculate)
    submit_weight_reply(current, current.scope, "reply-1",
                        WeightAnswer(status="provided", weight_g="180"), execute, journal)
    restored = WeightFollowup(current.scope, request, initial)
    with pytest.raises(ValueError, match="different reply or input"):
        submit_weight_reply(restored, current.scope, reply_id,
                            WeightAnswer(status="provided", weight_g=grams), execute, journal)
    assert restored.status == "waiting_for_weight"
    recalculate.assert_called_once()


def test_concurrent_claim_invokes_the_analysis_graph_once(pending_items):
    ((current, request, initial), _), recalculate, _ = pending_items
    competing = WeightFollowup(current.scope, request, initial)
    journal = JournalFixture()
    execute = execution_callback(journal, recalculate)
    answer = WeightAnswer(status="provided", weight_g="180")
    started, finish = Event(), Event()

    def delayed(execution_id, scope, request):
        started.set()
        assert finish.wait(timeout=10)
        return execute(execution_id, scope, request)

    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(submit_weight_reply, current, current.scope, "reply-1", answer, delayed, journal)
        try:
            assert started.wait(timeout=10)
            with pytest.raises(WeightExecutionPending):
                submit_weight_reply(competing, competing.scope, "reply-1", answer, execute, journal)
        finally:
            finish.set()
        expected = first.result(timeout=10)
    assert submit_weight_reply(competing, competing.scope, "reply-1", answer, execute, journal) == expected
    recalculate.assert_called_once()


def test_result_save_failure_requires_reconciliation_before_retry(pending_items):
    ((current, request, initial), _), recalculate, _ = pending_items
    journal = JournalFixture()
    execute = execution_callback(journal, recalculate)
    answer = WeightAnswer(status="provided", weight_g="180")
    completed = Mock(side_effect=OSError("synthetic journal write failure"))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(journal, "complete", completed)
        with pytest.raises(OSError, match="write failure"):
            submit_weight_reply(current, current.scope, "reply-1", answer, execute, journal)
    restored = WeightFollowup(current.scope, request, initial)
    with pytest.raises(WeightExecutionPending, match="pending reconciliation") as error:
        submit_weight_reply(restored, current.scope, "reply-1", answer, execute, journal)
    assert restored.status == "waiting_for_weight"
    execution_id, request_digest, saved_result = completed.call_args.args
    assert error.value.execution_id == execution_id

    # Substitute for the caller recovering the already-computed result by execution ID.
    journal.complete(execution_id, request_digest, saved_result)
    assert submit_weight_reply(restored, current.scope, "reply-1", answer, execute, journal) == saved_result
    assert restored.status == "recalculated"
    recalculate.assert_called_once()


def test_unknown_reply_does_not_claim_an_analysis_execution(pending_items):
    ((current, _, initial), _), recalculate, _ = pending_items
    journal = JournalFixture()
    result = submit_weight_reply(current, current.scope, "reply-unknown",
                                 WeightAnswer(status="unknown"), recalculate, journal)
    assert result == initial
    assert current.status == "ended_weight_unknown"
    assert journal.records == {}
    recalculate.assert_not_called()
