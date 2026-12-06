"""Replay-safe boundary for one weight recalculation with a caller-owned journal."""

from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Literal, Protocol

from fridge_bridge.contracts import digest

from .followup_question import apply_analysis_answer
from .schemas import AnalysisInput, AnalysisResult
from .weight_followup import ItemScope, WeightAnswer, WeightFollowup


@dataclass(frozen=True)
class WeightExecutionClaim:
    request_digest: str
    state: Literal["claimed", "in_progress", "completed"]
    result: AnalysisResult | None = None


class WeightExecutionJournal(Protocol):
    """The caller supplies atomic claims and durable results, scoped to its trusted task."""

    def claim(self, execution_id: str, request_digest: str) -> WeightExecutionClaim:
        """Create one claim or return the existing record, retaining its original digest."""
        ...

    def complete(self, execution_id: str, request_digest: str, result: AnalysisResult) -> None:
        """Persist the result for the matching claim before returning."""
        ...


class WeightExecutionPending(RuntimeError):
    """The current execution must be reconciled before it can be retried."""

    def __init__(self, execution_id: str):
        super().__init__("Analysis execution outcome is pending reconciliation")
        self.execution_id = execution_id


def _execute_once(
    execution_id: str,
    request_digest: str,
    scope: ItemScope,
    request: AnalysisInput,
    recalculate: Callable[[str, ItemScope, AnalysisInput], AnalysisResult],
    journal: WeightExecutionJournal,
) -> AnalysisResult:
    claim = journal.claim(execution_id, request_digest)
    if claim.request_digest != request_digest:
        raise ValueError("Execution already claimed for different reply or input")
    if claim.state == "in_progress" and claim.result is None:
        raise WeightExecutionPending(execution_id)
    if claim.state == "completed" and claim.result is not None:
        result = AnalysisResult.model_validate(claim.result.model_dump())
    elif claim.state == "claimed" and claim.result is None:
        finished = recalculate(execution_id, scope, request)
        result = AnalysisResult.model_validate(finished.model_dump())
    else:
        raise ValueError("Invalid analysis execution journal record")

    if result.request_id != request.request_id or result.weight_g != request.weight_g:
        raise ValueError("Analysis execution result does not match the current item")
    if claim.state == "claimed":
        journal.complete(execution_id, request_digest, result.model_copy(deep=True))
    return result


def submit_weight_reply(
    flow: WeightFollowup,
    scope: ItemScope,
    reply_id: str,
    answer: WeightAnswer,
    recalculate: Callable[[str, ItemScope, AnalysisInput], AnalysisResult],
    journal: WeightExecutionJournal,
) -> AnalysisResult:
    """Give the winning caller the execution ID for analysis and later reconciliation."""

    def run_once(bound_scope: ItemScope, request: AnalysisInput) -> AnalysisResult:
        # One weight execution per item and input version. The payload also binds the reply ID.
        execution_id = digest({"kind": "analysis_weight_recalculation_v1", "scope": asdict(bound_scope)})
        request_digest = digest({"reply_id": reply_id, "input": request.model_dump(mode="json")})
        return _execute_once(execution_id, request_digest, bound_scope, request, recalculate, journal)

    return flow.submit(scope, reply_id, answer, run_once)


def submit_analysis_reply(
    scope: ItemScope,
    reply_id: str,
    request: AnalysisInput,
    initial: AnalysisResult,
    field: str,
    answer: str | None,
    recalculate: Callable[[str, ItemScope, AnalysisInput], AnalysisResult],
    journal: WeightExecutionJournal,
) -> AnalysisResult:
    """Journal one reply for the current authorized item and input version."""
    if not reply_id.strip():
        raise ValueError("Missing analysis reply ID")
    updated = apply_analysis_answer(request, initial, field, answer)
    execution_id = digest({"kind": "analysis_followup_v1", "scope": asdict(scope)})
    request_digest = digest({
        "reply_id": reply_id,
        "field": field,
        "answer": answer,
        "input": (updated or request).model_dump(mode="json"),
        "initial": initial.model_dump(mode="json"),
    })

    def execute(run_id: str, bound_scope: ItemScope, bound_request: AnalysisInput) -> AnalysisResult:
        if updated is None:
            return initial
        return recalculate(run_id, bound_scope, bound_request)

    return _execute_once(execution_id, request_digest, scope, updated or request, execute, journal)
