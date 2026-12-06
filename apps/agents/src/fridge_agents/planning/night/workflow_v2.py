"""⑤ V2 的图内重算及③④共用的上下文决策。"""

from datetime import date
from typing import NotRequired, TypedDict

from fridge_bridge.contracts import ID
from langgraph.graph import END, START, StateGraph

from fridge_agents.planning.models import RankingPolicy
from fridge_agents.planning.night.learning_v2 import (
    EvidenceChange,
    LearningView,
    RecordRef,
    diff_view,
    merge_revisions,
    recompute,
    scope_matches,
    season_of,
)
from fridge_agents.planning.night.signals_v2 import build_signal_graph


class RecomputeState(TypedDict):
    current: list[dict]
    changes: list[dict]
    reviewed: list[dict]
    previous: dict
    as_of: str
    event: NotRequired[dict | None]
    revisions: NotRequired[list[dict]]
    view: NotRequired[dict]
    delta: NotRequired[dict | None]


class LearningState(RecomputeState):
    extraction_invocation_id: ID
    review_invocation_id: ID
    records: NotRequired[list[dict]]
    signals: NotRequired[list[dict]]


def build_learning_graph(extract_model, review_model):
    """单个授权文本页与同一工作集的结构化事实、删除变更合流。"""

    def prepare(state):
        before = {
            row.source.record_id: row for row in merge_revisions((), state["current"])
        }
        latest = merge_revisions(state["current"], state["changes"])
        return {
            "records": [
                row.record.model_dump(mode="json")
                for row in latest
                if row.record is not None
                and row.record.feedback_text
                and before.get(row.source.record_id) != row
            ]
        }

    def collect(state):
        return {"reviewed": [*state["reviewed"], *state["signals"]]}

    graph = StateGraph(LearningState)
    graph.add_node("prepare_text_page", prepare)
    graph.add_node(
        "review_feedback", build_signal_graph(extract_model, review_model).compile()
    )
    graph.add_node("join_reviewed_feedback", collect)
    graph.add_node("recompute_learning", build_recompute_graph().compile())
    graph.add_edge(START, "prepare_text_page")
    graph.add_edge("prepare_text_page", "review_feedback")
    graph.add_edge("review_feedback", "join_reviewed_feedback")
    graph.add_edge("join_reviewed_feedback", "recompute_learning")
    graph.add_edge("recompute_learning", END)
    return graph


def build_recompute_graph():
    def merge(state):
        revisions = merge_revisions(state["current"], state["changes"])
        return {"revisions": [record.model_dump(mode="json") for record in revisions]}

    def compute(state):
        # 夜间按快照实际日统计。未来计划日的适用性由读取侧核对。
        event = RecordRef.model_validate(state["event"]) if state.get("event") else None
        view = recompute(
            [EvidenceChange.model_validate(row) for row in state["revisions"]],
            state["reviewed"],
            as_of=date.fromisoformat(state["as_of"]),
            event=event,
        )
        return {"view": view.model_dump(mode="json")}

    def diff(state):
        delta = diff_view(
            LearningView.model_validate(state["previous"]),
            LearningView.model_validate(state["view"]),
        )
        return {"delta": delta.model_dump(mode="json") if delta.changed else None}

    graph = StateGraph(RecomputeState)
    graph.add_node("merge_current_revisions", merge)
    graph.add_node("recompute", compute)
    graph.add_node("diff", diff)
    graph.add_edge(START, "merge_current_revisions")
    graph.add_edge("merge_current_revisions", "recompute")
    graph.add_edge("recompute", "diff")
    graph.add_edge("diff", END)
    return graph


def next_context_question(
    *,
    taste_conflict,
    selected_subject,
    record=None,
    modification_matters=False,
    asked=(),
):
    """返回需要由③保存的补问键和用户可读问题。"""
    if taste_conflict and selected_subject is None:
        return "meal-taste-subject", "这顿按谁的口味做？"
    if (
        record is not None
        and record.modification_mentioned
        and record.actual_recipe is None
        and modification_matters
    ):
        key = f"modification:{record.source.record_id}:{record.source.revision}"
        if key not in asked:
            return key, "你上次改了哪一步？记不清也可以跳过。"
    return None


def active_projections(view, day, *, event=None, subject_id=None):
    return [
        item
        for item in view.candidates
        if item.state == "active"
        and (item.subject_id is None or item.subject_id == subject_id)
        and scope_matches(item.scope, day, event=event)
        and (item.season_cycle is None or item.season_cycle == season_of(day)[1])
    ]


def rank_feasible(
    options,
    view,
    *,
    planned_for,
    event=None,
    subject_id=None,
    priority="effort",
    policy=None,
):
    """只给已通过硬筛的选项软排序。options 为 (option_id, targets, 基础分)。"""
    axes = ("effort", "taste", "timing")
    if priority not in axes:
        raise ValueError("未知排序维度")
    axes = (priority, *(axis for axis in axes if axis != priority))
    policy = policy or RankingPolicy()
    progress = min(
        1,
        max(0, len(view.effective_dates) - policy.history_days + 1)
        / policy.maturity_ramp_days,
    )
    weight = policy.immature_history_weight + progress * (
        policy.mature_history_weight - policy.immature_history_weight
    )
    active = active_projections(view, planned_for, event=event, subject_id=subject_id)
    ranked = []
    for option_id, targets, score in options:
        keys = {target.key for target in targets}
        matched = [item for item in active if item.target.key in keys]
        scores = {
            axis: weight
            * (
                any(
                    item.target.axis == axis and item.stance == "for"
                    for item in matched
                )
                - any(
                    item.target.axis == axis and item.stance == "against"
                    for item in matched
                )
            )
            for axis in axes
        }
        # 未成熟历史只稍微调整已有基础分，成熟后首先考虑用户选择的维度。
        ranked.append(
            (
                option_id,
                scores,
                tuple(ref for item in matched for ref in item.support),
                score,
            )
        )
    return sorted(
        ranked,
        key=lambda item: (
            -(
                item[3]
                + sum(item[1][axis] / (2**index) for index, axis in enumerate(axes))
            )
        ),
    )
