"""草稿、规则与独立复核的扩展图。正式工具由可信适配器注入。"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import NotRequired, TypedDict

from fridge_bridge.business import Issue, ProposalBinding, ProposalCreate, proposal_hash
from fridge_bridge.contracts import DTO, ID, ErrorBody
from fridge_bridge.runtime import PlannerRequest, ReviewerRequest
from langgraph.errors import GraphBubbleUp
from langgraph.graph import END, START, StateGraph
from pydantic import Field

from fridge_agents.orchestration.meal import RunScope


class ReviewInput(DTO):
    request: PlannerRequest
    scope: RunScope
    proposal: ProposalCreate


class SavedDraft(ProposalBinding):
    pass


class RuleVerdict(ProposalBinding):
    passed: bool
    eligible_option_ids: list[ID] = Field(default_factory=list)
    issues: list[Issue] = Field(default_factory=list)
    can_revise: bool = False


class ReviewVerdict(ProposalBinding):
    passed: bool
    planner_invocation_id: ID
    reviewer_invocation_id: ID
    approved_option_ids: list[ID] = Field(default_factory=list)
    issues: list[Issue] = Field(default_factory=list)
    can_revise: bool = False


class ProposalOutcome(DTO):
    ready: bool = False
    saved: SavedDraft | None = None
    confirmable_option_ids: list[ID] = Field(default_factory=list)
    issues: list[Issue] = Field(default_factory=list)
    error: ErrorBody | None = None


@dataclass(frozen=True)
class ReviewServices:
    save: Callable[[ReviewInput, SavedDraft | None], SavedDraft]
    validate: Callable[[ReviewInput, SavedDraft], RuleVerdict]
    review_identity: Callable[[ReviewInput, SavedDraft], ReviewerRequest]
    review: Callable[[ReviewInput, SavedDraft, ReviewerRequest], ReviewVerdict]
    record: Callable[[ReviewInput, SavedDraft, RuleVerdict, ReviewerRequest, ReviewVerdict], None]
    revise: Callable[[ReviewInput, list[Issue]], ProposalCreate] | None = None


class ReviewState(TypedDict):
    input: ReviewInput
    saved: NotRequired[SavedDraft | None]
    rules: NotRequired[RuleVerdict | None]
    reviewer: NotRequired[ReviewerRequest | None]
    review: NotRequired[ReviewVerdict | None]
    revisions: NotRequired[int]
    outcome: NotRequired[ProposalOutcome | None]


def _check_binding(saved: SavedDraft, value: ProposalBinding):
    if (saved.result_ref, saved.expected_proposal_version, saved.payload_hash) != (
        value.result_ref,
        value.expected_proposal_version,
        value.payload_hash,
    ):
        raise ValueError("复核证据的提案版本或哈希不匹配")


def build_review_graph(services: ReviewServices) -> StateGraph[ReviewState]:
    def initialize(state: ReviewState):
        value = ReviewInput.model_validate(state["input"])
        if value.scope.task_id != value.request.task_id:
            raise ValueError("复核任务不匹配")
        return {
            "input": value,
            "saved": None,
            "rules": None,
            "reviewer": None,
            "review": None,
            "revisions": 0,
            "outcome": None,
        }

    def save(state: ReviewState):
        saved = SavedDraft.model_validate(services.save(state["input"], state["saved"]))
        if saved.payload_hash != proposal_hash(state["input"].proposal):
            raise ValueError("保存回执与草稿内容不匹配")
        previous = state["saved"]
        if previous is not None and (
            saved.result_ref != previous.result_ref
            or saved.expected_proposal_version != previous.expected_proposal_version + 1
            or saved.payload_hash == previous.payload_hash
        ):
            raise ValueError("修订须生成同一提案的新版本及哈希")
        return {"saved": saved, "rules": None, "review": None, "reviewer": None}

    def validate(state: ReviewState):
        rules = RuleVerdict.model_validate(services.validate(state["input"], state["saved"]))
        _check_binding(state["saved"], rules)
        option_ids = _option_ids(state["input"].proposal)
        if set(rules.eligible_option_ids) - option_ids:
            raise ValueError("规则判定包含不存在的选项")
        return {"rules": rules}

    def review(state: ReviewState):
        value, saved = state["input"], state["saved"]
        reviewer = ReviewerRequest.model_validate(services.review_identity(value, saved))
        _check_binding(saved, reviewer)
        planner = value.request
        if reviewer.invocation_id == planner.invocation_id:
            raise ValueError("复核必须使用独立调用身份")
        if (reviewer.request_id, reviewer.task_id, reviewer.context_id, reviewer.planner_invocation_id) != (
            planner.request_id,
            planner.task_id,
            planner.context_id,
            planner.invocation_id,
        ):
            raise ValueError("独立复核调用身份不匹配")
        verdict = ReviewVerdict.model_validate(services.review(value, saved, reviewer))
        _check_binding(saved, verdict)
        if (verdict.planner_invocation_id, verdict.reviewer_invocation_id) != (
            planner.invocation_id,
            reviewer.invocation_id,
        ):
            raise ValueError("复核回执调用身份不匹配")
        eligible = set(state["rules"].eligible_option_ids)
        extra = set(verdict.approved_option_ids) - eligible
        if extra:
            # 复核通过项超出 T04 合格集合：确实是选项却没过业务规则，按 blocked 处理；
            # 引用了不存在的选项仍视为复核证据无效。
            if extra - set(_option_ids(state["input"].proposal)):
                raise ValueError("复核通过项超出业务规则合格集合")
            verdict = verdict.model_copy(
                update={
                    "passed": False,
                    "approved_option_ids": [
                        item
                        for item in verdict.approved_option_ids
                        if item in eligible
                    ],
                    "issues": [
                        *verdict.issues,
                        *[
                            Issue(
                                code="REVIEW_OPTION_NOT_ELIGIBLE",
                                message="复核通过项中有的未通过业务规则",
                                field=f"payload.options.{item}",
                                severity="hard",
                            )
                            for item in sorted(extra)
                        ],
                    ],
                }
            )
        return {"reviewer": reviewer, "review": verdict}

    def after_verdict(state: ReviewState):
        if state["outcome"] is not None:
            return END
        verdict = state["review"] or state["rules"]
        if verdict.passed:
            return "review" if state["review"] is None else "record"
        if verdict.can_revise and state["revisions"] < 1 and services.revise is not None:
            return "revise"
        return "blocked"

    def revise(state: ReviewState):
        verdict = state["review"] or state["rules"]
        proposal = ProposalCreate.model_validate(services.revise(state["input"], verdict.issues))
        previous = state["input"].proposal
        if proposal.kind != previous.kind or proposal.expected_versions != previous.expected_versions:
            raise ValueError("修订须绑定原业务类型及可信版本")
        return {
            "input": state["input"].model_copy(update={"proposal": proposal}),
            "revisions": state["revisions"] + 1,
        }

    def record(state: ReviewState):
        services.record(state["input"], state["saved"], state["rules"], state["reviewer"], state["review"])
        options = sorted(set(state["rules"].eligible_option_ids) & set(state["review"].approved_option_ids))
        ready = bool(options) if state["input"].proposal.kind == "meal" else True
        return {
            "outcome": ProposalOutcome(
                ready=ready,
                saved=state["saved"],
                confirmable_option_ids=options,
                issues=[*state["rules"].issues, *state["review"].issues],
            )
        }

    def blocked(state: ReviewState):
        verdict = state["review"] or state["rules"]
        # 未通过的结论也要写复核证据：否则平台只看到 blocked，数据库里查不到原因。
        if state.get("saved") is not None and state.get("reviewer") is not None:
            try:
                services.record(
                    state["input"],
                    state["saved"],
                    state["rules"],
                    state["reviewer"],
                    verdict,
                )
            except Exception:  # noqa: BLE001 -- 记录失败不改变 blocked 结论
                pass
        return {"outcome": ProposalOutcome(saved=state["saved"], issues=verdict.issues)}

    def guarded(node):
        def run(state: ReviewState):
            try:
                return node(state)
            except GraphBubbleUp:
                raise
            except Exception as exc:
                # 平台侧只看到 PROPOSAL_PROCESSING_FAILED；落盘保留根因便于定位。
                import os
                import traceback

                path = os.environ.get(
                    "AGENTFRIDGE_REVIEW_DEBUG_LOG", "/app/data/review-debug.log"
                )
                if path:
                    try:
                        with open(path, "a", encoding="utf-8") as log:
                            log.write(f"node={node.__name__}\n")
                            traceback.print_exc(file=log)
                            log.write("\n")
                    except OSError:
                        pass
                return {
                    "outcome": ProposalOutcome(
                        saved=state.get("saved"),
                        error=ErrorBody(
                            code="PROPOSAL_PROCESSING_FAILED",
                            message=(
                                "草稿处理、业务校验或独立复核未完成"
                                f"（{node.__name__}: {type(exc).__name__}: {str(exc)[:120]}）"
                            ),
                        ),
                    )
                }

        return run

    graph = StateGraph(ReviewState)
    graph.add_node("initialize", initialize)
    for name, node in (
        ("save", save),
        ("validate", validate),
        ("review", review),
        ("revise", revise),
        ("record", record),
        ("blocked", blocked),
    ):
        graph.add_node(name, guarded(node))
    graph.add_edge(START, "initialize")
    graph.add_edge("initialize", "save")
    graph.add_conditional_edges(
        "save", lambda s: END if s["outcome"] else "validate", {END: END, "validate": "validate"}
    )
    for name in ("validate", "review"):
        graph.add_conditional_edges(
            name, after_verdict, {key: key for key in (END, "review", "record", "revise", "blocked")}
        )
    graph.add_conditional_edges(
        "revise", lambda s: END if s["outcome"] else "save", {END: END, "save": "save"}
    )
    graph.add_edge("record", END)
    graph.add_edge("blocked", END)
    return graph


def _option_ids(proposal: ProposalCreate) -> set[str]:
    if proposal.kind == "meal":
        return {item.option_id for item in proposal.payload.options}
    return set()
