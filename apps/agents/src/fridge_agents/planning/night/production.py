"""⑤ V2 的授权读取和内部事务边界，对应 A 的 night-learning-1 契约。"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Literal

from fridge_bridge.business import Version
from fridge_bridge.contracts import ID, digest
from pydantic import Field, model_validator

from fridge_agents.orchestration.meal import MealInput
from fridge_agents.planning.night.learning_v2 import (
    LearningDelta,
    LearningView,
    MealRecord,
    RecordRef,
    Target,
)
from fridge_agents.planning.night.preferences import NightDTO
from fridge_agents.planning.night.workflow_v2 import active_projections, rank_feasible


class MealLearningScope(NightDTO):
    """由授权调用层给出已确认的本餐日期、事件与评价主体。"""

    planned_on: date
    event: RecordRef | None = None
    subject_id: ID | None = None
    priority: Literal["effort", "taste", "timing"] = "effort"


class LearningRead(NightDTO):
    context_id: ID
    expected_profile_version: Version
    planned_on: date
    event: RecordRef | None = None
    subject_id: ID | None = None


class LearningReadResult(LearningView):
    context_id: ID
    profile_version: Version
    learning_version: Version
    retired_ids: tuple[ID, ...] = ()
    taste_conflict: bool = Field(default=False, strict=True)
    modification: MealRecord | None = None
    modification_matters: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def current_candidates(self):
        ids = [row.candidate_id for row in self.candidates]
        if len(ids) != len(set(ids)) or set(ids).intersection(self.retired_ids):
            raise ValueError("学习视图候选重复或已失效")
        return self


@dataclass(frozen=True)
class NightLearningPorts:
    resolve_meal: Callable[[MealInput], MealLearningScope]
    read_night_learning: Callable[
        [MealInput, Literal["health", "meal"], LearningRead], LearningReadResult
    ]
    targets_for_option: Callable[[MealInput, object], tuple[Target, ...]]

    def rank(self, meal, options, learning, scope, policy):
        def option_id(option):
            return (
                option.option_id
                if hasattr(option, "option_id")
                else option.candidate_id
            )

        by_id = {option_id(option): option for option in options}
        active = active_projections(
            learning, scope.planned_on, event=scope.event, subject_id=scope.subject_id
        )
        evidence = {}
        order = []
        # 保留无需补购优先。仅对已通过④硬筛的候选加减排序权重。
        for shopping in (False, True):
            group = [
                option
                for option in options
                if bool(option.additional_ingredients) == shopping
            ]
            scores = [
                (
                    option_id(option),
                    self.targets_for_option(meal, option),
                    -index * 0.02,
                )
                for index, option in enumerate(group)
            ]
            target_keys = {
                key: {target.key for target in targets} for key, targets, _ in scores
            }
            for key, weights, refs, _ in rank_feasible(
                scores,
                learning,
                planned_for=scope.planned_on,
                event=scope.event,
                subject_id=scope.subject_id,
                priority=scope.priority,
                policy=policy,
            ):
                order.append(by_id[key])
                if any(weights.values()):
                    evidence[key] = {
                        "weights": weights,
                        "sources": [ref.model_dump(mode="json") for ref in refs],
                        "candidate_ids": [
                            candidate.candidate_id
                            for candidate in active
                            if candidate.target.key in target_keys[key]
                        ],
                    }
        return order, evidence


class NightLearningCommit(NightDTO):
    contract_version: Literal["night-learning-1"] = "night-learning-1"
    operation_id: ID
    batch_id: ID
    snapshot_ref: ID
    expected_profile_version: Version
    expected_learning_version: Version
    delta: LearningDelta | None

    @model_validator(mode="after")
    def nonempty_delta(self):
        if self.delta is not None and not self.delta.changed:
            raise ValueError("无变化应使用 delta: null")
        return self

    def request_digest(self):
        return digest(self.model_dump(mode="json"))


class NightLearningReceipt(NightDTO):
    contract_version: Literal["night-learning-1"] = "night-learning-1"
    operation_id: ID
    batch_id: ID
    outcome: Literal["changed", "no_change"]
    profile_version: Version
    learning_version: Version
    retired_ids: tuple[ID, ...]
    effective_dates: tuple[date, ...]
    effective_day_count: int = Field(ge=0, strict=True)

    def verify(self, command):
        changed = command.delta is not None
        if (
            self.operation_id != command.operation_id
            or self.batch_id != command.batch_id
            or self.profile_version != command.expected_profile_version
            or self.learning_version != command.expected_learning_version + int(changed)
            or self.outcome != ("changed" if changed else "no_change")
            or set(self.retired_ids) != set(command.delta.retire_ids if changed else ())
            or len(set(self.effective_dates)) != len(self.effective_dates)
            or self.effective_day_count != len(self.effective_dates)
            or (
                changed
                and command.delta.effective_dates is not None
                and set(self.effective_dates) != set(command.delta.effective_dates)
            )
        ):
            raise ValueError("学习事务回执与原请求不匹配")
        return self
