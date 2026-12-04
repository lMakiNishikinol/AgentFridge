"""③④与唯一主图的装配；端口由可信调用层注入，checkpoint 只存 JSON。"""

from copy import deepcopy
from datetime import UTC, datetime
from typing import Literal

from fridge_bridge.business import ContextResult, Text
from fridge_bridge.contracts import digest
from pydantic import Field

from fridge_agents.orchestration.main import MainServices, PlanningBranch
from fridge_agents.orchestration.meal import (
    MealInput,
    RecipeSearchData,
    RetrievalPlan,
    ScopedRead,
)
from fridge_agents.orchestration.tools import PlanningResult
from fridge_agents.planning.intent import PlanningIntentRouter
from fridge_agents.planning.interview import (
    HealthInterview,
    InterviewState,
    InterviewTurn,
    active_facts,
)
from fridge_agents.planning.meal import MealPlanner
from fridge_agents.planning.meal_evidence import PlanningDTO


class PlanningContext(ScopedRead[ContextResult]):
    default_reference: list[Text] = Field(default_factory=list, max_length=20)


class PlanningControl(PlanningDTO):
    action: Literal["message", "pause", "resume", "skip", "preview"] = "message"
    mode: Literal["new", "reheat", "remix"] = "new"
    innovation: bool = Field(default=False, strict=True)


class PlanningIntegration:
    def __init__(
        self, model, read_context, workflow, search, *, clock=lambda: datetime.now(UTC)
    ):
        if workflow.web is not None:
            raise ValueError("WEB_PERSISTENCE_NOT_BOUND")
        self.interview = HealthInterview(model, clock=clock)
        self.read_context, self.workflow, self.search, self.clock = (
            read_context,
            workflow,
            search,
            clock,
        )

    def _check_time(self, value):
        if self.clock() >= value.request.execution_not_after:
            raise ValueError("EXECUTION_EXPIRED")

    def __call__(self, value, route, snapshot):
        self._check_time(value)
        state = deepcopy(snapshot)
        # 绑定原消息及运行身份；不把拼接后的对话作为新 source_text。
        identity = {
            "household_id": value.scope.household_id,
            "task_id": value.request.task_id,
            "thread_id": value.request.thread_id,
            "context_id": value.request.context_id,
        }
        if state and state["identity"] != identity:
            raise ValueError("PLANNING_SCOPE_MISMATCH")
        state.setdefault("identity", identity)
        turns = state.setdefault("turns", {})
        original = value.model_dump(mode="json")
        request_id = value.request.request_id
        if request_id in turns:
            if turns[request_id] != original:
                raise ValueError("TASK_INPUT_CONFLICT")
        elif any(
            t["request"]["invocation_id"] == value.request.invocation_id
            for t in turns.values()
        ):
            raise ValueError("TASK_INPUT_CONFLICT")
        turns[request_id] = original
        control = PlanningControl.model_validate(value.conditions.get("c_workflow", {}))
        meal = MealInput(
            request=value.request,
            scope=value.scope,
            conditions=deepcopy(value.conditions),
            user_turns=[t["request"]["query"] for t in turns.values()],
            retrieval=RetrievalPlan(mode="dependent"),
        )
        # 不信任 MainInput.context。每一轮/分支都走当前授权 T01 窄端口。
        raw = self.read_context(meal)
        read = PlanningContext.model_validate(
            raw.model_dump() if hasattr(raw, "model_dump") else raw
        )
        self._check_time(value)
        if read.scope != value.scope:
            raise ValueError("CONTEXT_SCOPE_MISMATCH")
        if read.error is not None:
            return PlanningBranch(PlanningResult(error=read.error), state)
        context = read.data
        if (
            context.context_id != value.request.context_id
            or context.versions.profile_version is None
        ):
            raise ValueError("FRESH_CONTEXT_REQUIRED")
        state.setdefault("reads", {}).setdefault(request_id, {})[route] = {
            "scope": value.scope.model_dump(mode="json"),
            "context_id": context.context_id,
            "versions": context.versions.model_dump(mode="json"),
            "context_hash": digest(context.model_dump(mode="json")),
            "default_reference": list(read.default_reference),
        }
        if route == "health":
            result = self._health(value, state, read, control)
        elif route == "meal":
            result = self._meal(value, meal, state, context, control)
        else:
            raise ValueError("PLANNING_ROUTE_INVALID")
        self._check_time(value)
        return PlanningBranch(result, state)

    def _health(self, value, state, read, control):
        context = read.data
        state.pop("health_binding", None)
        if "interview" in state:
            interview = InterviewState.model_validate(state["interview"])
            if interview.profile_version > context.versions.profile_version:
                raise ValueError("STALE_PROFILE_VERSION")
            if interview.profile_version < context.versions.profile_version:
                previous_question = interview.pending_question
                interview = InterviewState.model_validate(
                    self.interview.refresh(state["interview"], context)
                )
                interview.default_reference = read.default_reference
                if (
                    interview.profile_conflicts
                    or interview.pending_question != previous_question
                ):
                    # 新版本已改变问题；旧补答不能冒充新问题的回答。
                    state["interview"] = interview.model_dump(mode="json")
                    return self._health_result(interview)
            elif interview.base_profile != context.profile.explicit:
                raise ValueError("PROFILE_CHANGED_WITHOUT_VERSION")
            interview.default_reference = read.default_reference
        else:
            interview = InterviewState(
                task_id=value.request.task_id,
                context_id=context.context_id,
                profile_version=context.versions.profile_version,
                base_profile=context.profile.explicit,
                default_reference=read.default_reference,
            )
        turn = InterviewTurn(
            task_id=value.request.task_id,
            context_id=context.context_id,
            message_id=value.request.request_id,
            invocation_id=value.request.invocation_id,
            # RunScope 从0起，访谈协议从1起；原计数仍完整保存在 turns。
            input_version=value.scope.input_version + 1,
            profile_version=context.versions.profile_version,
            execution_not_after=value.request.execution_not_after,
            text=value.request.query,
            action=control.action,
            reply_to_question=interview.pending_question.key
            if interview.pending_question
            else None,
        )
        interview = InterviewState.model_validate(
            self.interview.advance(interview.model_dump(mode="json"), turn)
        )
        state["interview"] = interview.model_dump(mode="json")
        result = self._health_result(interview)
        if not result.missing_fields:
            state["health_binding"] = {
                "request_id": value.request.request_id,
                "invocation_id": value.request.invocation_id,
                "scope": value.scope.model_dump(mode="json"),
                "context_id": context.context_id,
                "profile_version": context.versions.profile_version,
            }
        return result

    @staticmethod
    def _health_result(interview):
        if interview.next_action in {"ask", "paused", "refresh_context"}:
            return PlanningResult(
                reply=interview.pending_question.text
                if interview.pending_question
                else "访谈已暂停，请明确恢复或查看预览。",
                missing_fields=["health_interview"],
            )
        return PlanningResult(
            reply=interview.answer
            or (
                interview.preview.preview_text
                if interview.preview
                else "本轮饮食信息已整理。"
            )
        )

    def _meal(self, value, meal, state, context, control):
        binding = state.get("health_binding")
        if "interview" in state:
            expected = {
                "request_id": value.request.request_id,
                "invocation_id": value.request.invocation_id,
                "scope": value.scope.model_dump(mode="json"),
                "context_id": context.context_id,
                "profile_version": context.versions.profile_version,
            }
            if binding != expected:
                raise ValueError("CURRENT_HEALTH_REQUIRED")
            interview = InterviewState.model_validate(state["interview"])
            if (
                interview.last_input_version != value.scope.input_version + 1
                or interview.messages.get(value.request.request_id)
                != value.request.query
                or interview.profile_version != context.versions.profile_version
                or interview.base_profile != context.profile.explicit
                or interview.pending_question
                or interview.next_action not in {"answered", "preview", "ready"}
            ):
                raise ValueError("CURRENT_HEALTH_REQUIRED")
            # 当前回合绑定校验通过后，从本次用餐任务重建有效条件。
            planning = meal.conditions.setdefault("c_planning", {})
            active = active_facts(interview.facts)
            for field in ("preferences", "excluded_foods"):
                current = [
                    f.value
                    for f in interview.facts
                    if f.message_id == value.request.request_id
                    and f.scope == "current"
                    and f.field == field
                    and not f.clear
                ]
                if current != interview.current_conditions.get(field, []):
                    raise ValueError("CURRENT_CONDITIONS_INVALID")
                effective = [
                    fact.value
                    for fact in active
                    if fact.scope == "current"
                    and fact.field == field
                    and not fact.clear
                ]
                planning[field] = list(
                    dict.fromkeys([*planning.get(field, []), *effective])
                )
        planner = MealPlanner(
            clock=self.workflow.extension.clock, policy=self.workflow.extension.policy
        )
        missing = planner.check_requirements(meal, context)
        if missing is not None:
            return missing
        found = ScopedRead[RecipeSearchData].model_validate(
            self.search(meal, planner.build_query(meal, context))
        )
        self._check_time(value)
        if found.scope != meal.scope:
            raise ValueError("SEARCH_SCOPE_MISMATCH")
        if found.error is not None:
            return PlanningResult(error=found.error)
        output = self.workflow.run(
            meal, context, found.data, mode=control.mode, innovation=control.innovation
        )
        state["meal"] = output
        if output["extension"] is not None:
            from fridge_agents.planning.meal_evidence import ExtensionResult

            extension = ExtensionResult.model_validate(output["extension"])
            if not extension.candidates:
                missing = sorted(
                    {
                        item.code
                        for item in extension.issues
                        if item.severity == "missing"
                    }
                )[:30]
                details = "；".join(item.message for item in extension.issues[:5])[
                    :1200
                ]
                return PlanningResult(
                    reply=("当前没有可确认的扩展菜谱。" + details),
                    missing_fields=missing,
                )
            # 尚未冻结多消息/新配方公开Schema；保留原输出但不伪造旧提案hash。
            return PlanningResult(
                reply="扩展菜谱的图内结果已保存；公开提案转换尚未接通，暂不能进入用户确认。"
            )
        if output["conventional"] is not None:
            return PlanningResult.model_validate(output["conventional"])
        return PlanningResult(reply="当前没有可确认菜谱，请补充食材或制作条件。")


def build_planning_services(
    model,
    read_context,
    workflow,
    search,
    *,
    clock=lambda: datetime.now(UTC),
    **services,
):
    """显式装配，无 fixture、默认凭据或隐式生产启用。"""
    return MainServices(
        router=PlanningIntentRouter(model, clock=clock),
        planning=PlanningIntegration(
            model, read_context, workflow, search, clock=clock
        ),
        **services,
    )
