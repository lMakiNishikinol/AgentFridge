"""③图内访谈协议和纯 JSON 状态；主图独占等待、授权读取及业务写入。"""

import hashlib
import json
from copy import deepcopy
from datetime import UTC, datetime
from functools import lru_cache
from typing import Literal, TypedDict

from fridge_bridge.business import ContextResult, HealthChanges, Text, Version
from fridge_bridge.contracts import DTO, ID
from langgraph.errors import GraphBubbleUp
from langgraph.graph import END, START, StateGraph
from pydantic import AwareDatetime, ConfigDict, Field, model_validator

from fridge_agents.planning.evidence import (
    explicit_clear,
    explicit_correction,
    numeric_quote_contains,
)
from fridge_agents.planning.skills import load_skill


class InterviewDTO(DTO):
    model_config = ConfigDict(revalidate_instances="always")


def affirmative_scope(text):
    return text.strip().strip("。！!，, ") in {
        "是",
        "是的",
        "是，全家",
        "适用于全家",
        "全家都适用",
        "确认适用于全家",
    }


def personal_scope(text):
    return text.strip().strip("。！!，, ") in {
        "不是",
        "不",
        "不是全家",
        "只适用于我",
        "只对我",
        "仅我",
        "仅对我",
    }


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
    scope: Literal["personal", "family", "current"] = "personal"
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
        if fact.clear:
            if fact.field not in {
                "preferences",
                "excluded_foods",
            } or not explicit_clear(fact.quote):
                raise ValueError("LEDGER_CLEAR_INVALID")
        elif fact.field in {"energy_kcal_target", "protein_g_target"}:
            if not numeric_quote_contains(fact.value, fact.quote):
                raise ValueError("LEDGER_NUMBER_INVALID")
        elif fact.value not in fact.quote:
            raise ValueError("LEDGER_QUOTE_INVALID")
        if fact.scope == "family" and (
            not any(term in fact.quote for term in ["全家", "家庭", "家里人"])
            or any(
                term in fact.quote
                for term in [
                    "不是全家",
                    "不适用全家",
                    "只有我",
                    "仅我",
                    "未确认",
                    "不确定",
                    "不知道",
                ]
            )
        ):
            raise ValueError("LEDGER_FAMILY_SCOPE_INVALID")
        if any(
            old not in active
            or seen[old].field != fact.field
            or seen[old].message_id == fact.message_id
            or ((seen[old].scope == "current") != (fact.scope == "current"))
            for old in fact.supersedes
        ):
            raise ValueError("LEDGER_CORRECTION_INVALID")
        if fact.supersedes and not explicit_correction(messages[fact.message_id]):
            raise ValueError("LEDGER_CORRECTION_NOT_EXPLICIT")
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
            or not (
                affirmative_scope(confirmation.quote)
                if confirmation.scope == "family"
                else personal_scope(confirmation.quote)
            )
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
    pending_question: InterviewQuestion | None = None
    last_input_version: int = 0
    receipts: dict[str, dict] = Field(default_factory=dict, max_length=100)
    next_action: Literal[
        "ready", "ask", "paused", "preview", "answered", "refresh_context"
    ] = "ready"
    preview: SummaryOutput | None = None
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
        state.current_conditions = {}
        state.next_action = "ask" if state.pending_question else "ready"
        if state.profile_conflicts:
            HealthInterview._preview(state)
        return state.model_dump(mode="json")

    def advance(self, snapshot: dict, turn: InterviewTurn) -> dict:
        state = InterviewState.model_validate(deepcopy(snapshot))
        turn = InterviewTurn.model_validate(turn)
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
        state.preview = None
        state.answer = None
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
            if (
                state.pending_question
                and state.pending_question.scope_fact_ids
                and (affirmative_scope(turn.text) or personal_scope(turn.text))
            ):
                state.scope_confirmations.append(
                    ScopeConfirmation(
                        message_id=turn.message_id,
                        quote=turn.text,
                        fact_ids=state.pending_question.scope_fact_ids,
                        scope="family" if affirmative_scope(turn.text) else "personal",
                    )
                )
                state.answered_keys.append(state.pending_question.key)
                state.pending_question = None
                self._preview(state)
            else:
                self._extract(state, turn)
        state.last_input_version = turn.input_version
        state.receipts[turn.invocation_id] = {
            "input_hash": digest,
            "input_version": turn.input_version,
        }
        return InterviewState.model_validate(state.model_dump(mode="json")).model_dump(
            mode="json"
        )

    def _extract(self, state, turn):
        relevant = (
            {fact.message_id for fact in active_facts(state.facts)}
            | {confirmation.message_id for confirmation in state.scope_confirmations}
            | set(list(state.messages)[-3:-1])
        )
        try:
            output = InterviewExtraction.model_validate(
                self.model(
                    InterviewExtraction,
                    load_skill("diet-health-interview"),
                    {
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
                        "facts": [
                            f.model_dump(mode="json") for f in active_facts(state.facts)
                        ],
                        "pending_question": state.pending_question.model_dump(
                            mode="json"
                        )
                        if state.pending_question
                        else None,
                        "answered_keys": state.answered_keys,
                        "default_reference": state.default_reference,
                        "explicit_profile": state.base_profile.model_dump(mode="json")
                        if state.base_profile
                        else None,
                    },
                )
            )
        except GraphBubbleUp:
            raise
        except Exception as exc:
            raise ValueError("INTERVIEW_MODEL_FAILED") from exc
        if turn.execution_not_after <= self.clock():
            raise ValueError("EXECUTION_EXPIRED")
        self._apply(state, turn, output)

    @staticmethod
    def _apply(state, turn, output):
        ids = {f.fact_id for f in state.facts}
        active_ids = {f.fact_id for f in active_facts(state.facts)}
        for fact in output.facts:
            if (
                fact.message_id != turn.message_id
                or fact.fact_id in ids
                or fact.quote not in turn.text
            ):
                raise ValueError("FACT_EVIDENCE_INVALID")
            if fact.field in {"energy_kcal_target", "protein_g_target"}:
                if fact.clear or not numeric_quote_contains(fact.value, fact.quote):
                    raise ValueError("FACT_NUMBER_INVALID")
            elif not fact.clear and fact.value not in fact.quote:
                raise ValueError("FACT_QUOTE_INVALID")
            if fact.clear and (
                fact.field not in {"preferences", "excluded_foods"}
                or not explicit_clear(fact.quote)
            ):
                raise ValueError("CLEAR_NOT_EXPLICIT")
            if fact.scope == "family" and not any(
                word in fact.quote for word in ["全家", "家庭", "家里人"]
            ):
                raise ValueError("FAMILY_SCOPE_UNCONFIRMED")
            if fact.scope == "family" and any(
                word in fact.quote
                for word in ["不是全家", "不适用全家", "只有我", "仅我"]
            ):
                raise ValueError("FAMILY_SCOPE_UNCONFIRMED")
            if set(fact.supersedes) - active_ids:
                raise ValueError("CORRECTION_REFERENCE_INVALID")
            if fact.supersedes and not explicit_correction(turn.text):
                raise ValueError("CORRECTION_NOT_EXPLICIT")
            if any(
                old.field != fact.field
                for old in state.facts
                if old.fact_id in fact.supersedes
            ):
                raise ValueError("CORRECTION_FIELD_MISMATCH")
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
            raise ValueError("QUESTION_SCOPE_INTERNAL")
        if question and question.key in state.answered_keys:
            raise ValueError("QUESTION_ALREADY_ANSWERED")
        state.pending_question = question
        state.answer = output.answer
        if question:
            state.next_action = "ask"
        elif output.intent == "consult":
            if not output.answer:
                raise ValueError("CONSULT_ANSWER_REQUIRED")
            state.next_action = "answered"
        else:
            HealthInterview._preview(state)

    @staticmethod
    def _preview(state, *, partial=False):
        if state.profile_conflicts:
            state.pending_question = InterviewQuestion(
                key="profile-conflict",
                text="画像版本已变化。请核对这些字段并明确纠正旧访谈事实："
                + "、".join(state.profile_conflicts),
            )
            state.next_action = "ask"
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
            state.pending_question = InterviewQuestion(
                key="family-scope:" + fingerprint([f.fact_id for f in unresolved])[:12],
                text="这些饮食偏好或限制是否适用于全家？请明确哪些内容适用。",
                scope_fact_ids=[f.fact_id for f in unresolved[:30]],
            )
            state.next_action = "ask"
            return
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
        except ValueError:
            state.pending_question = InterviewQuestion(
                key="target-conflict",
                text="已有目标存在冲突，请明确纠正为哪个数值，并指出被替代的目标。",
            )
            state.next_action = "ask"
            return
        state.pending_question = None
        state.next_action = "preview"
