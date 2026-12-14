"""③图内访谈协议和纯 JSON 状态；主图独占等待、授权读取及业务写入。"""

import hashlib
import json
import logging
from copy import deepcopy
from datetime import UTC, datetime
from functools import lru_cache
from typing import Literal, TypedDict

from fridge_bridge.business import ContextResult, HealthChanges, Text, Version
from fridge_bridge.contracts import DTO, ID
from langgraph.errors import GraphBubbleUp
from langgraph.graph import END, START, StateGraph
from pydantic import AwareDatetime, ConfigDict, Field, model_validator

from fridge_agents.planning.evidence import numeric_quote_contains

log = logging.getLogger("fridge_agents.planning.interview")
from fridge_agents.planning.skills import load_skill


class InterviewDTO(DTO):
    model_config = ConfigDict(revalidate_instances="always")


def fingerprint(value):
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode()
    ).hexdigest()


class InterviewFact(InterviewDTO):
    fact_id: ID
    message_id: ID
    field: Literal[
        "self_report",
        "preferences",
        "excluded_foods",
        "energy_kcal_target",
        "protein_g_target",
    ]
    value: Text
    quote: Text
    certainty: Literal["certain", "uncertain"]
    action: Literal["set", "clear", "correct"]
    scope: Literal["personal", "family", "current"]
    number: Text | None = None
    unit: Text | None = None
    supersedes: list[ID] = Field(default_factory=list, max_length=30)
    clear: bool = False


class InterviewQuestion(InterviewDTO):
    key: ID
    text: Text
    optional: bool = False
    scope_fact_ids: list[ID] = Field(default_factory=list, max_length=30)


class InterviewExtraction(InterviewDTO):
    intent: Literal["consult", "profile", "correct", "meal", "clarify"]
    facts: list[InterviewFact] = Field(default_factory=list, max_length=30)
    question: InterviewQuestion | None = None
    answer: Text | None = None


class InterviewTurn(InterviewDTO):
    task_id: ID
    context_id: ID
    message_id: ID
    invocation_id: ID
    input_version: int = Field(ge=1, strict=True)
    profile_version: Version
    execution_not_after: AwareDatetime
    text: Text
    action: Literal["message", "pause", "resume", "skip", "preview"] = "message"
    reply_to_question: ID | None = None


class SupervisorReading(InterviewDTO):
    """主管对本轮原话的判读。

    ③不再用关键词表猜“这句是不是确认”“这句话主张的是全家还是个人”：确认与否、范围
    由主管按整段上下文判断，程序只做结构校验。判读偏向推进（激进）：用户重复、附和、
    换一种说法都算确认，只有明确要改内容或提出别的问题才算回应别的事。
    """

    verdict: Literal["confirm", "revise", "unrelated"] = "revise"
    scope: Literal["family", "personal", "unknown"] = "unknown"


class ScopeConfirmation(InterviewDTO):
    message_id: ID
    quote: Text
    fact_ids: list[ID] = Field(min_length=1, max_length=30)
    scope: Literal["family", "personal"] = "family"


def validate_ledger(facts, messages, confirmations):
    seen = {}
    active = set()
    for fact in facts:
        if (
            fact.fact_id in seen
            or fact.message_id not in messages
            or fact.quote not in messages[fact.message_id]
        ):
            raise ValueError("LEDGER_EVIDENCE_INVALID")
        if fact.certainty != "certain":
            raise ValueError("LEDGER_CERTAINTY_INVALID")
        if (
            (fact.clear and fact.action != "clear")
            or (not fact.clear and fact.supersedes and fact.action != "correct")
            or (not fact.clear and not fact.supersedes and fact.action != "set")
        ):
            raise ValueError("LEDGER_ACTION_INVALID")
        if fact.clear and fact.field not in {"preferences", "excluded_foods"}:
            raise ValueError("LEDGER_CLEAR_INVALID")
        if fact.field in {"energy_kcal_target", "protein_g_target"} and not fact.clear:
            if not fact.number or not fact.unit or not numeric_quote_contains(fact.number, fact.quote):
                raise ValueError("LEDGER_NUMBER_INVALID")
        # 范围是否成立由主管判读决定（见 _apply），这里只保证账本自洽：
        # 没有再按“全家/一家子”这类关键词否定已成立的家庭事实，否则主管判过的事实
        # 一落盘就会被自己的校验驳回。
        if any(
            old not in active
            or seen[old].field != fact.field
            or seen[old].message_id == fact.message_id
            or ((seen[old].scope == "current") != (fact.scope == "current"))
            or (fact.clear and seen[old].scope != fact.scope)
            for old in fact.supersedes
        ):
            raise ValueError("LEDGER_CORRECTION_INVALID")
        seen[fact.fact_id] = fact
        active.difference_update(fact.supersedes)
        active.add(fact.fact_id)
    scopes = {}
    for confirmation in confirmations:
        if len(set(confirmation.fact_ids)) != len(confirmation.fact_ids):
            raise ValueError("SCOPE_REFERENCE_DUPLICATED")
        for fid in confirmation.fact_ids:
            if fid in scopes and scopes[fid] != confirmation.scope:
                raise ValueError("SCOPE_CONFIRMATION_CONFLICT")
            scopes[fid] = confirmation.scope
        if (
            confirmation.message_id not in messages
            or messages[confirmation.message_id] != confirmation.quote
        ):
            raise ValueError("SCOPE_CONFIRMATION_INVALID")
        if any(
            fid not in seen
            or seen[fid].scope != "personal"
            or seen[fid].field == "self_report"
            for fid in confirmation.fact_ids
        ):
            raise ValueError("SCOPE_CONFIRMATION_REFERENCE_INVALID")


class SummaryInput(InterviewDTO):
    base_profile: HealthChanges | None = None
    facts: list[InterviewFact]
    profile_version: Version
    messages: dict[str, Text] = Field(default_factory=dict, max_length=100)
    scope_confirmations: list[ScopeConfirmation] = Field(
        default_factory=list, max_length=100
    )

    @model_validator(mode="after")
    def evidence(self):
        validate_ledger(self.facts, self.messages, self.scope_confirmations)
        return self


class SummaryOutput(InterviewDTO):
    changes: dict
    bindings: dict[str, list[ID]]
    unknown_fields: list[str]
    self_reports: list[InterviewFact]
    profile_version: Version
    evidence_hash: str
    strategy_version: str = "profile-summary-v2"
    requires_user_confirmation: Literal[True] = True
    public_payload_ready: Literal[False] = False
    scope_bindings: dict[str, list[ID]] = Field(default_factory=dict)
    preview_text: str = Field(default="", max_length=20000)
    instruction_hash: str = ""


class InterviewState(InterviewDTO):
    schema_version: Literal[1] = 1
    task_id: ID
    context_id: ID
    profile_version: Version
    base_profile: HealthChanges | None = None
    default_reference: list[Text] = Field(default_factory=list, max_length=20)
    messages: dict[str, Text] = Field(default_factory=dict, max_length=100)
    facts: list[InterviewFact] = Field(default_factory=list, max_length=300)
    answered_keys: list[ID] = Field(default_factory=list, max_length=100)
    # 已经真正问出口的问题 key。同一个问题不重复追问，是“别反复问已知内容”的硬约束。
    asked_keys: list[ID] = Field(default_factory=list, max_length=100)
    pending_question: InterviewQuestion | None = None
    last_input_version: int = 0
    receipts: dict[str, dict] = Field(default_factory=dict, max_length=100)
    next_action: Literal[
        "ready", "ask", "paused", "preview", "answered", "refresh_context"
    ] = "ready"
    preview: SummaryOutput | None = None
    # 预览是原样重申时附在 preview_text 末尾的提示；写进状态才能和总结子图逐字对齐。
    preview_hint: str = Field(default="", max_length=200)
    current_conditions: dict[str, list[str]] = Field(default_factory=dict)
    answer: Text | None = None
    scope_confirmations: list[ScopeConfirmation] = Field(
        default_factory=list, max_length=100
    )
    profile_conflicts: dict[str, list[ID]] = Field(default_factory=dict, max_length=10)

    @model_validator(mode="after")
    def evidence(self):
        validate_ledger(self.facts, self.messages, self.scope_confirmations)
        if self.preview:
            expected = summarize(
                SummaryInput(
                    base_profile=self.base_profile,
                    facts=self.facts,
                    profile_version=self.profile_version,
                    messages=self.messages,
                    scope_confirmations=self.scope_confirmations,
                )
            )
            resolved = {
                fid
                for confirmation in self.scope_confirmations
                for fid in confirmation.fact_ids
            }
            unresolved = [
                fact
                for fact in active_facts(self.facts)
                if fact.scope == "personal"
                and fact.field != "self_report"
                and fact.fact_id not in resolved
            ]
            if unresolved:
                expected.unknown_fields.extend(
                    "family_scope:" + fact.fact_id for fact in unresolved
                )
                expected.preview_text += (
                    "\n家庭适用范围未确认的条目已排除，详见 unknown_fields。"
                )
            if self.preview_hint:
                expected.preview_text += self.preview_hint
            if self.preview.strategy_version == "profile-summary-v1":
                if any(
                    getattr(self.preview, field) != getattr(expected, field)
                    for field in [
                        "changes",
                        "bindings",
                        "profile_version",
                        "self_reports",
                    ]
                ):
                    raise ValueError("LEGACY_SUMMARY_INVALID")
                self.preview = expected
            elif self.preview.strategy_version != "profile-summary-v2":
                raise ValueError("SUMMARY_STRATEGY_UNKNOWN")
            for field in [
                "changes",
                "bindings",
                "scope_bindings",
                "profile_version",
                "evidence_hash",
                "self_reports",
                "preview_text",
                "unknown_fields",
                "instruction_hash",
            ]:
                if getattr(self.preview, field) != getattr(expected, field):
                    raise ValueError("SUMMARY_SNAPSHOT_INVALID")
        return self


def active_facts(facts):
    replaced = {old for fact in facts for old in fact.supersedes}
    return [fact for fact in facts if fact.fact_id not in replaced]


# 预览已经给出、这轮又没有新信息时，把预览原样再交付一次，并告诉用户怎么落库。
_PREVIEW_HINT_REAFFIRM = "\n以上内容与上一轮一致。如无补充，回复「确认」即可保存。"


def ask(state, question):
    """把问题挂到状态上，并记下已经问过——同一个 key 不会再问第二次。"""
    state.pending_question = question
    if question.key not in state.asked_keys:
        state.asked_keys.append(question.key)
    state.next_action = "ask"


@lru_cache(maxsize=1)
def _summary_graph():
    """总结内部子图：不向任何公共 HealthPayload 冒充多轮来源。"""

    class State(TypedDict):
        input: dict
        eligible: list[dict]
        output: dict

    def normalize(state):
        data = SummaryInput.model_validate(state["input"])
        facts = active_facts(data.facts)
        confirmed = {
            fid
            for confirmation in data.scope_confirmations
            for fid in confirmation.fact_ids
            if confirmation.scope == "family"
        }
        return {
            "eligible": [
                f.model_dump(mode="json")
                for f in facts
                if (f.scope == "family" or f.fact_id in confirmed)
                and f.field != "self_report"
            ]
        }

    def draft(state):
        data = SummaryInput.model_validate(state["input"])
        changes, bindings = {}, {}
        for raw in state["eligible"]:
            fact = InterviewFact.model_validate(raw)
            field = fact.field
            bindings.setdefault(field, []).append(fact.fact_id)
            if field in {"preferences", "excluded_foods"}:
                previous = changes.get(
                    field, getattr(data.base_profile, field, None) or []
                )
                changes[field] = (
                    [] if fact.clear else list(dict.fromkeys([*previous, fact.value]))
                )
            else:
                if field in changes and changes[field] != fact.value:
                    raise ValueError("UNRESOLVED_TARGET_CONFLICT")
                changes[field] = fact.value
        output = SummaryOutput(
            instruction_hash=fingerprint(load_skill("profile-summary")),
            changes=changes,
            bindings=bindings,
            unknown_fields=[
                key
                for key in [
                    "preferences",
                    "excluded_foods",
                    "energy_kcal_target",
                    "protein_g_target",
                ]
                if key not in changes and getattr(data.base_profile, key, None) is None
            ],
            self_reports=[
                f for f in active_facts(data.facts) if f.field == "self_report"
            ],
            profile_version=data.profile_version,
            evidence_hash=fingerprint(data.model_dump(mode="json")),
            scope_bindings={
                field: list(
                    dict.fromkeys(
                        confirmation.message_id
                        for confirmation in data.scope_confirmations
                        if set(confirmation.fact_ids) & set(ids)
                    )
                )
                for field, ids in bindings.items()
            },
        )
        descriptions = {
            "preferences": "饮食偏好",
            "excluded_foods": "饮食限制",
            "energy_kcal_target": "用户明确给出的能量目标",
            "protein_g_target": "用户明确给出的蛋白质目标",
        }
        lines = ["家庭画像待确认预览（尚未写入）："]
        for key, changed in changes.items():
            text = (
                "明确清空"
                if changed == []
                else "、".join(str(item)[:80] for item in changed[:10])
                if isinstance(changed, list)
                else changed
            )
            lines.append(descriptions.get(key, key) + "：" + text)
        if output.self_reports:
            lines.append(
                "个人自述（不作为家庭共同病史）："
                + "；".join(f.value[:120] for f in output.self_reports[:5])
            )
        lines.append(
            "未知项："
            + "、".join(output.unknown_fields or ["无新增数值；未变更内容保持原值"])
        )
        output.preview_text = "\n".join(lines)
        return {"output": output.model_dump(mode="json")}

    def check(state):
        result = SummaryOutput.model_validate(state["output"])
        if result.changes:
            HealthChanges.model_validate(result.changes)
        eligible = {f["fact_id"] for f in state["eligible"]}
        if any(set(ids) - eligible for ids in result.bindings.values()):
            raise ValueError("SUMMARY_EVIDENCE_INVALID")
        return {}

    graph = StateGraph(State)
    for name, node in [
        ("normalize", normalize),
        ("draft", draft),
        ("evidence_check", check),
    ]:
        graph.add_node(name, node)
    graph.add_edge(START, "normalize")
    graph.add_edge("normalize", "draft")
    graph.add_edge("draft", "evidence_check")
    graph.add_edge("evidence_check", END)
    return graph.compile()


def summarize(value: SummaryInput) -> SummaryOutput:
    value = SummaryInput.model_validate(value)
    result = _summary_graph().invoke({"input": value.model_dump(mode="json")})
    return SummaryOutput.model_validate(result["output"])


class HealthInterview:
    """调用方持久化返回的 JSON。相同调用回放不重付费，过期/版本变化先拒绝。"""

    def __init__(self, model, *, clock=lambda: datetime.now(UTC)):
        self.model, self.clock = model, clock

    @staticmethod
    def refresh(snapshot: dict, context: ContextResult) -> dict:
        """A 重新授权读取 T01 后调用；不把旧上下文伪装成刷新。"""
        state = InterviewState.model_validate(snapshot)
        context = ContextResult.model_validate(context)
        if (
            context.context_id != state.context_id
            or context.versions.profile_version is None
            or context.versions.profile_version <= state.profile_version
        ):
            raise ValueError("FRESH_CONTEXT_REQUIRED")
        state.profile_version = context.versions.profile_version
        confirmed = {
            fid
            for confirmation in state.scope_confirmations
            for fid in confirmation.fact_ids
            if confirmation.scope == "family"
        }
        for fact in active_facts(state.facts):
            if (
                (fact.scope == "family" or fact.fact_id in confirmed)
                and fact.field != "self_report"
                and getattr(state.base_profile, fact.field, None)
                != getattr(context.profile.explicit, fact.field, None)
            ):
                state.profile_conflicts.setdefault(fact.field, []).append(fact.fact_id)
        state.base_profile = context.profile.explicit
        state.preview, state.answer = None, None
        state.preview_hint = ""
        state.current_conditions = {}
        state.next_action = "ask" if state.pending_question else "ready"
        if state.profile_conflicts:
            HealthInterview._preview(state)
        return state.model_dump(mode="json")

    def read(self, snapshot: dict, turn: InterviewTurn) -> SupervisorReading:
        """主管判读本轮原话：是不是在确认待确认内容、这句话主张的家庭范围。

        每轮都读，所以“确认/范围”不再依赖关键词表；代价是③每轮多一次模型调用。
        """
        state = InterviewState.model_validate(snapshot)
        turn = InterviewTurn.model_validate(turn)
        payload = {
            "text": turn.text,
            "pending_question": state.pending_question.model_dump(mode="json")
            if state.pending_question
            else None,
            "pending_preview": state.preview.preview_text
            if state.preview is not None
            else None,
            "facts": [f.model_dump(mode="json") for f in active_facts(state.facts)],
            "messages": dict(list(state.messages.items())[-6:]),
            "explicit_profile": state.base_profile.model_dump(mode="json")
            if state.base_profile
            else None,
        }
        try:
            reading = SupervisorReading.model_validate(
                self.model(SupervisorReading, load_skill("supervisor-reading"), payload)
            )
        except GraphBubbleUp:
            raise
        except Exception as exc:
            raise ValueError("INTERVIEW_MODEL_FAILED") from exc
        if turn.execution_not_after <= self.clock():
            raise ValueError("EXECUTION_EXPIRED")
        return reading

    def advance(self, snapshot: dict, turn: InterviewTurn, reading=None) -> dict:
        state = InterviewState.model_validate(deepcopy(snapshot))
        turn = InterviewTurn.model_validate(turn)
        reading = SupervisorReading.model_validate(reading) if reading is not None else None
        if (state.task_id, state.context_id) != (turn.task_id, turn.context_id):
            raise ValueError("INTERVIEW_SCOPE_MISMATCH")
        if turn.execution_not_after <= self.clock():
            raise ValueError("EXECUTION_EXPIRED")
        if turn.profile_version < state.profile_version:
            raise ValueError("STALE_PROFILE_VERSION")
        if state.profile_version != turn.profile_version:
            state.next_action = "refresh_context"
            state.preview = None
            state.answer = None
            state.preview_hint = ""
            state.current_conditions = {}
            return state.model_dump(mode="json")
        digest = fingerprint(turn.model_dump(mode="json"))
        if turn.invocation_id in state.receipts:
            receipt = state.receipts[turn.invocation_id]
            if receipt["input_hash"] != digest:
                raise ValueError("INVOCATION_REUSED")
            if state.last_input_version != receipt["input_version"]:
                raise ValueError("STALE_TURN")
            return state.model_dump(mode="json")
        if (
            turn.input_version <= state.last_input_version
            or turn.message_id in state.messages
        ):
            raise ValueError("STALE_TURN")
        if (
            state.pending_question
            and turn.action in {"message", "skip"}
            and turn.reply_to_question != state.pending_question.key
        ):
            raise ValueError("QUESTION_MISMATCH")
        if turn.action == "skip" and (
            not state.pending_question or not state.pending_question.optional
        ):
            raise ValueError("REQUIRED_QUESTION")
        if state.next_action == "paused" and turn.action not in {
            "resume",
            "preview",
            "pause",
        }:
            raise ValueError("INTERVIEW_PAUSED")
        # 上一轮已经给过预览：这轮若只是重申或口头同意，不能当成“新话题”重新提问。
        pending_preview = state.preview
        state.preview = None
        state.answer = None
        state.preview_hint = ""
        state.current_conditions = {}
        state.messages[turn.message_id] = turn.text
        if turn.action == "pause":
            state.next_action = "paused"
        elif turn.action == "resume":
            state.next_action = "ask" if state.pending_question else "ready"
        elif turn.action == "preview":
            self._preview(state, partial=True)
        elif turn.action == "skip":
            state.answered_keys.append(state.pending_question.key)
            state.pending_question = None
            self._preview(state)
        else:
            answer_scope = (
                reading.scope
                if reading is not None
                and reading.scope != "unknown"
                and state.pending_question
                and state.pending_question.scope_fact_ids
                else None
            )
            if answer_scope is not None:
                state.scope_confirmations.append(
                    ScopeConfirmation(
                        message_id=turn.message_id,
                        quote=turn.text,
                        fact_ids=state.pending_question.scope_fact_ids,
                        scope=answer_scope,
                    )
                )
                state.answered_keys.append(state.pending_question.key)
                state.pending_question = None
                self._preview(state)
            else:
                self._extract(state, turn, pending_preview, reading)
        state.last_input_version = turn.input_version
        state.receipts[turn.invocation_id] = {
            "input_hash": digest,
            "input_version": turn.input_version,
        }
        return InterviewState.model_validate(state.model_dump(mode="json")).model_dump(
            mode="json"
        )

    def _extract(self, state, turn, pending_preview=None, reading=None):
        relevant = (
            {fact.message_id for fact in active_facts(state.facts)}
            | {confirmation.message_id for confirmation in state.scope_confirmations}
            | set(list(state.messages)[-3:-1])
        )
        payload = {
            "text": turn.text,
            "message_id": turn.message_id,
            "messages": {
                mid: text
                for mid, text in state.messages.items()
                if mid in relevant and mid != turn.message_id
            },
            "scope_confirmations": [
                confirmation.model_dump(mode="json")
                for confirmation in state.scope_confirmations
            ],
            "facts": [f.model_dump(mode="json") for f in active_facts(state.facts)],
            "pending_question": state.pending_question.model_dump(mode="json")
            if state.pending_question
            else None,
            "asked_keys": state.asked_keys,
            # 已给出的预览就是上下文：用户回“确认/就是这样”时不该再被当成新话题反问。
            "pending_preview": pending_preview.preview_text
            if pending_preview is not None
            else None,
            "answered_keys": state.answered_keys,
            "default_reference": state.default_reference,
            "explicit_profile": state.base_profile.model_dump(mode="json")
            if state.base_profile
            else None,
            # 主管判读：模型据此判断“这句是在确认/在主张家庭范围”，而不是靠程序的关键词表。
            "supervisor": reading.model_dump(mode="json") if reading is not None else None,
        }
        skill = load_skill("diet-health-interview") + (
            "\n每条 fact 必须声明 action、certainty、scope、clear 和 supersedes；"
            "新增用 set；非清除的更正用 correct 并明确列出被替代的活跃事实 ID；"
            "明确清除用 clear 且 clear=true，仅在 supersedes 中列出要清除的同字段、同范围活跃事实 ID。"
            "数值目标还必须声明 number、unit，并让 quote 是当前消息中的精确连续原文片段。"
            "不要根据转述、否定引用或不确定表达生成事实；由你判断语义。"
        )
        first_problem = None
        # 引用校验不过多半是模型把原文改写了一遍；带着错误码重问一次，不直接判整轮失败。
        for attempt in range(2):
            if attempt:
                payload["retry_hint"] = (
                    f"上一次输出未通过校验：{first_problem}。"
                    "quote 必须逐字复制本轮 text 里的连续片段；"
                    "非数值事实的 value 必须是 quote 的子串；"
                    "没有把握的事实就不要输出。"
                )
            try:
                output = InterviewExtraction.model_validate(
                    self.model(InterviewExtraction, skill, payload)
                )
            except GraphBubbleUp:
                raise
            except Exception as exc:
                # 重试时模型不可用，错误仍归到第一次的校验原因上，别把证据问题说成模型故障。
                if attempt and first_problem is not None:
                    raise ValueError(first_problem) from exc
                raise ValueError("INTERVIEW_MODEL_FAILED") from exc
            if turn.execution_not_after <= self.clock():
                raise ValueError("EXECUTION_EXPIRED")
            try:
                self._apply(state, turn, output, pending_preview, reading)
                return
            except ValueError as exc:
                problem = str(exc)
                # 只对“引用/数值/家庭范围对不上原文”重问；更正类语义错误是确定性判定，重问也改不了。
                if attempt or not (
                    problem.startswith("FACT_")
                    or problem == "FAMILY_SCOPE_UNCONFIRMED"
                ):
                    raise
                first_problem = problem
                log.warning("访谈提取未通过校验，带提示重试一次：%s", problem)

    @staticmethod
    def _apply(state, turn, output, pending_preview=None, reading=None):
        ids = {f.fact_id for f in state.facts}
        active_ids = {f.fact_id for f in active_facts(state.facts)}
        for fact in output.facts:
            if (
                fact.message_id != turn.message_id
                or fact.fact_id in ids
                or fact.quote not in turn.text
            ):
                raise ValueError("FACT_EVIDENCE_INVALID")
            if fact.certainty != "certain":
                raise ValueError("FACT_HEDGED")
            if fact.field in {"energy_kcal_target", "protein_g_target"}:
                if fact.clear or not fact.number or not fact.unit or not numeric_quote_contains(fact.number, fact.quote):
                    raise ValueError("FACT_NUMBER_INVALID")
            if (
                (fact.clear and fact.action != "clear")
                or (not fact.clear and fact.supersedes and fact.action != "correct")
                or (not fact.clear and not fact.supersedes and fact.action != "set")
            ):
                raise ValueError("FACT_ACTION_INVALID")
            if fact.clear and fact.field not in {"preferences", "excluded_foods"}:
                raise ValueError("CLEAR_NOT_EXPLICIT")
            if fact.scope == "family" and reading is not None and reading.scope == "personal":
                raise ValueError("FAMILY_SCOPE_UNCONFIRMED")
            if set(fact.supersedes) - active_ids:
                raise ValueError("CORRECTION_REFERENCE_INVALID")
            if any(
                old.field != fact.field
                for old in state.facts
                if old.fact_id in fact.supersedes
            ):
                raise ValueError("CORRECTION_FIELD_MISMATCH")
            if fact.clear and any(
                old.fact_id in fact.supersedes and old.scope != fact.scope
                for old in state.facts
            ):
                raise ValueError("CORRECTION_REFERENCE_INVALID")
            ids.add(fact.fact_id)
            active_ids.difference_update(fact.supersedes)
        if state.pending_question and not output.facts and output.intent != "clarify":
            raise ValueError("ANSWER_WITHOUT_EVIDENCE")
        if state.pending_question and output.facts:
            state.answered_keys.append(state.pending_question.key)
        state.facts.extend(output.facts)
        remaining = {fact.fact_id for fact in active_facts(state.facts)}
        state.profile_conflicts = {
            field: ids
            for field, ids in state.profile_conflicts.items()
            if set(ids) & remaining
        }
        # 当次约束在每一轮重新产生，不能带到下次 input_version。
        state.current_conditions = {
            field: [
                f.value
                for f in output.facts
                if f.scope == "current" and f.field == field and not f.clear
            ]
            for field in ["preferences", "excluded_foods"]
        }
        question = output.question
        if question and question.scope_fact_ids:
            # 问到哪些事实属于家庭范围由程序按现有事实决定，模型给的引用只保留能对上的。
            known = {fact.fact_id for fact in state.facts}
            question = question.model_copy(
                update={
                    "scope_fact_ids": [
                        fid for fid in question.scope_fact_ids if fid in known
                    ]
                }
            )
        if question and question.key in state.answered_keys + state.asked_keys:
            # 同一个问题已经问过就不再追问，直接进入预览。
            log.warning("模型重复追问已答或已问过的问题 key=%s，已忽略该问题", question.key)
            question = None
        if (
            pending_preview is not None
            and not output.facts
            and output.intent != "consult"
        ):
            # 预览已经给出、这轮没有任何新增事实：用户是在重申同一件事或等着确认。
            # 此时再问“想确认哪一项、范围是不是全家”就是过度防御——原样再交付预览，
            # 由用户一句“确认”落库（确认由调用方按原话识别，不再经过模型）。
            log.warning("预览待确认时无新增事实，改为重复预览而不是再次追问")
            state.pending_question = None
            state.answer = None
            HealthInterview._preview(state, hint=_PREVIEW_HINT_REAFFIRM)
            return
        state.pending_question = question
        state.answer = output.answer
        if question:
            ask(state, question)
        elif output.intent == "consult":
            if not output.answer:
                raise ValueError("CONSULT_ANSWER_REQUIRED")
            state.next_action = "answered"
        else:
            HealthInterview._preview(state)

    @staticmethod
    def _preview(state, *, partial=False, hint=""):
        if state.profile_conflicts:
            ask(
                state,
                InterviewQuestion(
                    key="profile-conflict",
                    text="画像版本已变化。请核对这些字段并明确纠正旧访谈事实："
                    + "、".join(state.profile_conflicts),
                ),
            )
            return
        confirmed = {
            fid
            for confirmation in state.scope_confirmations
            for fid in confirmation.fact_ids
        }
        unresolved = [
            f
            for f in active_facts(state.facts)
            if f.scope == "personal"
            and f.field != "self_report"
            and f.fact_id not in confirmed
        ]
        if unresolved and not partial:
            key = "family-scope:" + fingerprint([f.fact_id for f in unresolved])[:12]
            if key not in state.asked_keys:
                ask(
                    state,
                    InterviewQuestion(
                        key=key,
                        text="这些饮食偏好或限制是否适用于全家？请明确哪些内容适用。",
                        scope_fact_ids=[f.fact_id for f in unresolved[:30]],
                    ),
                )
                return
            # 同一个范围问题已经问过一次：不再重复追问，按“未确认”排除后进入预览。
            log.warning("家庭范围问题已问过，改为按未确认进入预览")
        try:
            state.preview = summarize(
                SummaryInput(
                    base_profile=state.base_profile,
                    facts=state.facts,
                    profile_version=state.profile_version,
                    messages=state.messages,
                    scope_confirmations=state.scope_confirmations,
                )
            )
            state.preview.unknown_fields.extend(
                "family_scope:" + fact.fact_id for fact in unresolved
            )
            if unresolved:
                state.preview.preview_text += (
                    "\n家庭适用范围未确认的条目已排除，详见 unknown_fields。"
                )
            state.preview_hint = hint
            if hint:
                state.preview.preview_text += hint
        except ValueError:
            ask(
                state,
                InterviewQuestion(
                    key="target-conflict",
                    text="已有目标存在冲突，请明确纠正为哪个数值，并指出被替代的目标。",
                ),
            )
            return
        state.pending_question = None
        state.next_action = "preview"
