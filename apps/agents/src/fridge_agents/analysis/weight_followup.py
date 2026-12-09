"""Internal one-item weight follow-up. Caller owns checkpoint and trusted scope."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, model_validator

from fridge_agents.analysis.schemas import AnalysisInput, AnalysisResult, Positive

from .followup_question import next_analysis_question


class WeightAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    status: Literal["provided", "unknown"]
    weight_g: Positive | None = None

    @model_validator(mode="after")
    def check_weight(self):
        if (self.status == "provided") != (self.weight_g is not None):
            raise ValueError("Provide grams or explicitly mark the weight unknown")
        return self


@dataclass(frozen=True)
class ItemScope:
    task_id: str
    food_index: int
    input_version: int


class WeightReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    reply_id: str
    answer: WeightAnswer
    result: AnalysisResult


class WeightCheckpoint(BaseModel):
    """Serializable state for the caller's existing task checkpoint."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    version: Literal[1] = 1
    scope: ItemScope
    request: AnalysisInput
    initial: AnalysisResult
    receipt: WeightReceipt | None = None


class WeightFollowup:
    question = "这份食品重多少克？不知道也可以。"

    @classmethod
    def open_for_result(
        cls, scope: ItemScope, request: AnalysisInput, result: AnalysisResult,
    ) -> "WeightFollowup | None":
        """Offer weight only after the caller has resolved nutrition record selection."""
        question = next_analysis_question(request, result)
        if question is None or question.field != "weight_g":
            return None
        return cls(scope, request, result)

    def __init__(self, scope: ItemScope, request: AnalysisInput, initial: AnalysisResult):
        if (
            request.weight_g is not None
            or initial.weight_g is not None
            or initial.nutrition_for_weight is not None
            or initial.status != "needs_input"
            or "weight_g" not in initial.missing_fields
            or initial.request_id != request.request_id
        ):
            raise ValueError("Analysis is not waiting for the current item's weight")
        self.scope = scope
        self._request = request.model_copy(deep=True)
        self._initial = initial.model_copy(deep=True)
        self._receipt = None
        self.status = "waiting_for_weight"

    def checkpoint(self) -> WeightCheckpoint:
        receipt = None
        if self._receipt is not None:
            key, answer, result = self._receipt
            receipt = WeightReceipt(reply_id=key, answer=answer, result=result)
        return WeightCheckpoint(
            scope=self.scope, request=self._request, initial=self._initial, receipt=receipt,
        ).model_copy(deep=True)

    @classmethod
    def restore(cls, checkpoint: WeightCheckpoint, scope: ItemScope) -> "WeightFollowup":
        saved = WeightCheckpoint.model_validate(checkpoint.model_dump())
        if saved.scope != scope:
            raise ValueError("Checkpoint does not match the current item scope")
        flow = cls(scope, saved.request, saved.initial)
        if saved.receipt is not None:
            receipt = saved.receipt
            result = flow.submit(
                saved.scope, receipt.reply_id, receipt.answer,
                lambda _scope, _request: receipt.result,
            )
            if result != receipt.result:
                raise ValueError("Weight receipt differs from the restored result")
        return flow

    def submit(
        self, scope: ItemScope, reply_id: str, answer: WeightAnswer,
        recalculate: Callable[[ItemScope, AnalysisInput], AnalysisResult],
    ) -> AnalysisResult:
        if scope != self.scope or not reply_id.strip():
            raise ValueError("Reply does not match the pending item and input version")
        answer = WeightAnswer.model_validate(answer.model_dump())
        if self._receipt is not None:
            key, previous, result = self._receipt
            if key != reply_id or answer != previous:
                raise ValueError("Weight follow-up is already closed")
            return result.model_copy(deep=True)

        result = self._initial
        if answer.status == "provided":
            retry = AnalysisInput.model_validate(
                self._request.model_dump() | {"weight_g": answer.weight_g}
            )
            result = recalculate(scope, retry)
            if result.request_id != retry.request_id or result.weight_g != retry.weight_g:
                raise ValueError("Recalculation result does not match the current item")
        self._receipt = (reply_id, answer, result.model_copy(deep=True))
        self.status = "recalculated" if answer.status == "provided" else "ended_weight_unknown"
        return result.model_copy(deep=True)
