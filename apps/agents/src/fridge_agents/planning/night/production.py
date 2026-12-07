"""③④ adapters for the internal night-learning-1 contract."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from fridge_bridge.night_learning import (
    LearningRead,
    LearningReadResult,
    MealLearningScope,
    NightLearningCommit,
    NightLearningReceipt,
    Target,
)

from fridge_agents.orchestration.meal import MealInput
from fridge_agents.planning.night.workflow_v2 import active_projections, rank_feasible

__all__ = [
    "LearningRead",
    "LearningReadResult",
    "MealLearningScope",
    "NightLearningCommit",
    "NightLearningPorts",
    "NightLearningReceipt",
]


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
