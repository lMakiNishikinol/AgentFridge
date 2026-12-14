"""③④与唯一主图的装配；端口由可信调用层注入，checkpoint 只存 JSON。"""

from copy import deepcopy
from datetime import UTC, datetime
from typing import Literal

from fridge_bridge.business import (
    ContextResult,
    HealthChanges,
    HealthPayload,
    Ingredient,
    MealOption,
    MealPayload,
    ProposalCreate,
    SourceRef,
    Text,
    Versions,
)
from fridge_bridge.contracts import digest
from pydantic import Field, ValidationError

from fridge_agents.errors import AgentFailure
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
from fridge_agents.planning.night.production import (
    LearningRead,
    LearningReadResult,
    MealLearningScope,
)
from fridge_agents.planning.night.workflow_v2 import next_context_question


class PlanningContext(ScopedRead[ContextResult]):
    default_reference: list[Text] = Field(default_factory=list, max_length=20)


# 访谈提取的确定性校验失败 → 用一句可继续的追问代替整轮 BRANCH_FAILED。
# 只覆盖“用户换一种说法就能继续”的证据/范围问题；模型故障与过期仍然如实失败。
_CLARIFY = {
    "FAMILY_SCOPE_UNCONFIRMED": "这条限制是全家一起吃时都要避开，还是只适用于你个人？",
    "FACT_EVIDENCE_INVALID": "我没能把这句回答对应到画像字段，请直接说清楚要记的内容（例如：全家都不吃香菜）。",
    "FACT_NUMBER_INVALID": "营养目标需要明确的数字和单位，请再说一次（例如：每天蛋白质 60 克）。",
    "FACT_QUOTE_INVALID": "我没能在你的原话里核对到这条内容，请直接说出具体的食物或偏好。",
    "FACT_HEDGED": "这句还带着不确定，先不写入画像；确定后再说一次，例如：全家都不吃香菜。",
    "CLEAR_NOT_EXPLICIT": "如果要清空某条记录，请明确说“取消”或“清空”哪一项。",
    "CORRECTION_REFERENCE_INVALID": "要更正哪一条记录？请指出原来的那条忌口或偏好。",
    "CORRECTION_NOT_EXPLICIT": "如果要更正已有记录，请明确说“把……改成……”。",
}


class PlanningControl(PlanningDTO):
    action: Literal["message", "pause", "resume", "skip", "preview"] = "message"
    mode: Literal["new", "reheat", "remix"] = "new"
    innovation: bool = Field(default=False, strict=True)


class CandidateDishTitle(PlanningDTO):
    """只读取菜谱标题；畸形候选按不匹配处理，不能冒充点名菜。"""

    name: Text | None = None
    title: Text | None = None


def _title_matches_dishes(value: str, dishes: list[str]) -> bool:
    aliases = {
        "番茄炒蛋": ("番茄炒蛋", "西红柿炒蛋", "西红柿炒鸡蛋", "番茄炒鸡蛋"),
        "西红柿炒蛋": ("番茄炒蛋", "西红柿炒蛋", "西红柿炒鸡蛋", "番茄炒鸡蛋"),
        "青椒炒蛋": ("青椒炒蛋", "青椒炒鸡蛋", "青椒鸡蛋"),
        "菜泡饭": ("菜泡饭", "青菜泡饭"),
    }
    return any(
        variant in value
        for dish in dishes
        for variant in aliases.get(dish, (dish,))
    )


def _filter_named_dish_candidates(candidates, dishes: list[str]):
    return [
        candidate
        for candidate in candidates
        if _title_matches_dishes(candidate.title, dishes)
    ]


def _matches_named_dish(candidate, dishes: list[str]) -> bool:
    try:
        title = CandidateDishTitle.model_validate(
            {
                "name": candidate.recipe.get("name"),
                "title": candidate.recipe.get("title"),
            }
        )
    except (TypeError, ValueError):
        return False
    value = title.name or title.title
    return bool(value and _title_matches_dishes(value, dishes))


def _health_debug(line: str) -> None:
    """访谈确认漏触发时能定位原因；默认关闭，AGENTFRIDGE_HEALTH_DEBUG=1 才写。"""
    import os

    if os.environ.get("AGENTFRIDGE_HEALTH_DEBUG") != "1":
        return
    try:
        with open("/app/data/health-debug.log", "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def _health_changes(preview) -> HealthChanges | None:
    """把访谈总结里的可公开字段转成画像变更；自述与未知项不写进家庭限制。"""
    allowed = {
        "energy_kcal_target",
        "protein_g_target",
        "vitamin_targets",
        "excluded_foods",
        "preferences",
    }
    values = {
        key: value
        for key, value in (preview.changes or {}).items()
        if key in allowed and value not in (None, [], "")
    }
    return HealthChanges(**values) if values else None


def _health_changes_from_facts(interview) -> HealthChanges | None:
    """访谈没生成总结时，直接用已确认事实拼出画像变更，保证用户确认后一定落库。"""
    excluded, preferences = [], []
    values: dict = {}
    for fact in active_facts(interview.facts):
        if fact.clear:
            continue
        if fact.field == "excluded_foods":
            if fact.value not in excluded:
                excluded.append(fact.value)
        elif fact.field == "preferences":
            if fact.value not in preferences:
                preferences.append(fact.value)
        elif fact.field in {"energy_kcal_target", "protein_g_target"}:
            values[fact.field] = fact.value
    if excluded:
        values["excluded_foods"] = excluded
    if preferences:
        values["preferences"] = preferences
    return HealthChanges(**values) if values else None


class PlanningIntegration:
    def __init__(
        self,
        model,
        read_context,
        workflow,
        search,
        *,
        night_learning=None,
        refresh_read_context=None,
        web_store=None,
        clock=lambda: datetime.now(UTC),
    ):
        # 网页扩展要有可持久化的预算/回执账本，否则工作流无法在恢复后核对原操作。
        if workflow.web is not None and web_store is None:
            raise ValueError("WEB_PERSISTENCE_REQUIRED")
        self.interview = HealthInterview(model, clock=clock)
        self.night_learning = night_learning
        self.refresh_read_context = refresh_read_context or read_context
        self.web_store = web_store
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
        conditions = deepcopy(value.conditions)
        meal = MealInput(
            request=value.request,
            scope=value.scope,
            conditions=conditions,
            user_turns=[t["request"]["query"] for t in turns.values()],
            retrieval=RetrievalPlan(mode="dependent"),
        )
        read = self._read_t01(value, meal)
        learning = scope = None
        if self.night_learning is not None and read.data is not None:
            state.pop("night_consumption", None)
            if route == "health":
                state.pop("night_health", None)
            for attempt in range(2):
                context = read.data
                try:
                    scope = MealLearningScope.model_validate(
                        self.night_learning.resolve_meal(meal)
                    )
                    request = LearningRead(
                        context_id=context.context_id,
                        expected_profile_version=context.versions.profile_version,
                        planned_on=scope.planned_on,
                        event=scope.event,
                        subject_id=scope.subject_id,
                    )
                    projection = LearningReadResult.model_validate(
                        self.night_learning.read_night_learning(meal, route, request)
                    )
                except (AgentFailure, OSError, ValueError, TypeError):
                    break
                self._check_time(value)
                if (
                    projection.context_id == request.context_id
                    and projection.profile_version == request.expected_profile_version
                ):
                    learning = projection
                    break
                if attempt == 0:
                    read = self._read_t01(value, meal, refresh=True)
                    if read.error is not None:
                        break
        if read.error is not None:
            return PlanningBranch(PlanningResult(error=read.error), state)
        context = read.data
        state.setdefault("reads", {}).setdefault(request_id, {})[route] = {
            "scope": value.scope.model_dump(mode="json"),
            "context_id": context.context_id,
            "versions": context.versions.model_dump(mode="json"),
            "context_hash": digest(context.model_dump(mode="json")),
            "default_reference": list(read.default_reference),
        }
        if route == "health":
            result = self._health(value, state, read, control)
            if (
                learning is not None
                and not result.missing_fields
                and control.action == "message"
            ):
                result = self._learning_question(state, learning, scope) or result
        elif route == "meal":
            result = self._meal(value, meal, state, context, control, learning, scope)
        else:
            raise ValueError("PLANNING_ROUTE_INVALID")
        self._check_time(value)
        return PlanningBranch(result, state)

    def _read_t01(self, value, meal, *, refresh=False):
        reader = self.refresh_read_context if refresh else self.read_context
        raw = reader(meal)
        read = PlanningContext.model_validate(
            raw.model_dump() if hasattr(raw, "model_dump") else raw
        )
        self._check_time(value)
        if read.scope != value.scope:
            raise ValueError("CONTEXT_SCOPE_MISMATCH")
        if read.data is not None and (
            read.data.context_id != value.request.context_id
            or read.data.versions.profile_version is None
        ):
            raise ValueError("FRESH_CONTEXT_REQUIRED")
        return read

    @staticmethod
    def _learning_question(state, view, scope):
        state["night_health"] = {
            "learning_version": view.learning_version,
            "candidates": [
                candidate.model_dump(mode="json") for candidate in view.candidates
            ],
            "retired_ids": list(view.retired_ids),
        }
        asked = state.setdefault("night_questions_asked", [])
        question = next_context_question(
            taste_conflict=view.taste_conflict,
            selected_subject=scope.subject_id,
            record=view.modification,
            modification_matters=view.modification_matters,
            asked=asked,
        )
        if question is None:
            return None
        key, reply = question
        if key not in asked:
            asked.append(key)
        return PlanningResult(reply=reply, missing_fields=["night_learning_context"])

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
        # 主管先判读本轮原话：是不是在确认上一版预览、这句话主张的家庭范围。
        # “确认”与“全家/个人”都由主管按整段上下文判断，不再有确认词或范围关键词表。
        reading = (
            self.interview.read(interview.model_dump(mode="json"), turn)
            if control.action == "message"
            else None
        )
        if (
            reading is not None
            and reading.verdict == "confirm"
            and interview.pending_question is None
            and (interview.preview is not None or interview.facts)
        ):
            confirmed = self._health_result(
                interview,
                value.request.query,
                confirmed=True,
                source_ref=value.request.request_id,
            )
            if confirmed.proposal is not None:
                state["health_binding"] = {
                    "request_id": value.request.request_id,
                    "invocation_id": value.request.invocation_id,
                    "scope": value.scope.model_dump(mode="json"),
                    "context_id": context.context_id,
                    "profile_version": context.versions.profile_version,
                }
                return confirmed
        try:
            interview = InterviewState.model_validate(
                self.interview.advance(interview.model_dump(mode="json"), turn, reading)
            )
        except ValidationError:
            # 访谈台账校验失败（引用/范围等）时再问一次，而不是把整轮打成 BRANCH_FAILED。
            # 状态不推进；用户换一种说法即可继续。
            _health_debug(f"ledger invalid text={turn.text[:40]!r}")
            return PlanningResult(
                reply="我没能把这句话核对进画像记录，请换一种说法（例如：全家都不吃香菜）。",
                missing_fields=["health_interview"],
            )
        except ValueError as exc:
            # 证据/范围核对不上时再问一次，而不是把整轮打成 BRANCH_FAILED。
            # 状态不推进，用户换一种说法即可继续；无法澄清的原因仍然如实拒绝。
            if str(exc) == "ANSWER_WITHOUT_EVIDENCE" and interview.pending_question:
                # 上一轮的问题还在等回答，用户这轮却没说成可提取的事实：把原问题摆回去，
                # 不要整轮失败，也不要换成新问题（换成新问题就成了反复追问）。
                return PlanningResult(
                    reply="这个问题还需要你回答：" + interview.pending_question.text,
                    missing_fields=["health_interview"],
                )
            clarify = _CLARIFY.get(str(exc))
            if clarify is None:
                raise
            _health_debug(f"clarify reason={exc} text={turn.text[:40]!r}")
            return PlanningResult(reply=clarify, missing_fields=["health_interview"])
        state["interview"] = interview.model_dump(mode="json")
        result = self._health_result(interview, value.request.query)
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
    def _health_result(interview, text: str = "", *, confirmed=False, source_ref=None):
        if interview.next_action in {"ask", "paused", "refresh_context"}:
            return PlanningResult(
                reply=interview.pending_question.text
                if interview.pending_question
                else "访谈已暂停，请明确恢复或查看预览。",
                missing_fields=["health_interview"],
            )
        # 只有主管判读为确认、且确实有可落库的内容时才写画像；咨询态的回答不会顺手改画像。
        if confirmed:
            changes = (
                _health_changes(interview.preview)
                if interview.preview is not None
                else None
            ) or _health_changes_from_facts(interview)
            _health_debug(
                f"confirm text={text[:40]!r} next={interview.next_action} "
                f"preview={interview.preview is not None} "
                f"facts={[f.field + ':' + f.scope for f in active_facts(interview.facts)]} "
                f"changes={changes.model_dump(mode='json') if changes else None}"
            )
            if changes is not None:
                # 用户明确确认后把总结落成 kind=health 的提案，交给主图的 T02/T04/T05。
                return PlanningResult(
                    reply="已生成画像变更提案，正在做规则判定与独立复核。",
                    proposal=ProposalCreate(
                        kind="health",
                        payload=HealthPayload(changes=changes, source_text=text[:500]),
                        sources=[
                            SourceRef(
                                # 确认为独立一轮：来源就是这轮原话，不是上一轮的旧消息。
                                source_ref=source_ref
                                or list(interview.messages)[-1],
                                kind="user",
                                title="用户在访谈中明确确认",
                                observed_at=datetime.now(UTC),
                            )
                        ],
                        expected_versions=Versions(
                            profile_version=interview.profile_version
                        ),
                    ),
                )
            if interview.preview is not None:
                # 预览里没有可写字段（例如只有个人自述）：给出明确结论，别让用户反复“确认”。
                return PlanningResult(
                    reply="收到确认。这次没有需要写入的画像变更，预览里的未知项继续保持未知。"
                )
        return PlanningResult(
            reply=interview.answer
            or (
                interview.preview.preview_text
                if interview.preview
                else "本轮饮食信息已整理。"
            )
        )

    def _retrieval_fallback(self, found, context, meal):
        """Only propose a requested dish; otherwise rank by this-turn ingredient fit."""
        stock = {lot.name.strip() for lot in context.inventory if lot.name}
        conditions = MealPlanner.conditions(meal)
        explicit = set(conditions.pantry)
        dishes = conditions.dishes

        def rank(candidate):
            materials = (candidate.recipe or {}).get("materials") or []
            names = [
                item.get("name")
                for item in materials
                if isinstance(item, dict) and item.get("name")
            ]
            hits = sum(
                1
                for name in names
                if any(name in food or food in name for food in explicit)
            )
            missing = sum(
                1
                for name in names
                if name not in stock
                and not any(name in item or item in name for item in stock)
            )
            dish_miss = bool(dishes) and not _matches_named_dish(candidate, dishes)
            return (dish_miss, -hits, missing)

        ranked = sorted(found.data.items, key=rank)
        if dishes:
            ranked = [
                candidate
                for candidate in ranked
                if _matches_named_dish(candidate, dishes)
            ]
            if not ranked:
                names = "、".join(dishes)
                return PlanningResult(
                    reply=f"这次没找到『{names}』的做法，要按现有食材给你推个类似做法吗？",
                    missing_fields=["dish_not_found"],
                )
        ranked = ranked[:2]
        options = []
        for candidate in ranked:
            recipe = candidate.recipe or {}
            title = recipe.get("name")
            steps = recipe.get("step") or []
            materials = recipe.get("materials") or []
            if not isinstance(title, str) or not steps:
                continue
            options.append(
                MealOption(
                    option_id=candidate.recipe_id,
                    mode="new",
                    title=title,
                    ingredients=[
                        Ingredient(name=item.get("name"), quantity=None, unit=None)
                        for item in materials
                        if isinstance(item, dict) and item.get("name")
                    ],
                    steps=[str(step) for step in steps][:50],
                    source_refs=[candidate.recipe_id],
                )
            )
        if not options:
            return None
        return PlanningResult(
            reply="按现有食材给你两个简单方案，缺的料单列成补购。",
            proposal=ProposalCreate(
                kind="meal",
                payload=MealPayload(
                    options=options,
                    recommended_option_id=options[0].option_id,
                ),
                sources=[
                    SourceRef(
                        source_ref=option.option_id,
                        kind="knowledge",
                        title=option.title,
                        observed_at=datetime.now(UTC),
                    )
                    for option in options
                ],
                expected_versions=context.versions,
            ),
        )

    def _meal(self, value, meal, state, context, control, learning=None, scope=None):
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
        _health_debug(
            f"meal conditions={value.conditions.get('c_planning')} "
            f"request={value.request.request_id} "
            f"missing={missing.missing_fields if missing else None}"
        )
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
        dishes = MealPlanner.conditions(meal).dishes
        if dishes:
            matched = [
                item
                for item in found.data.items
                if _matches_named_dish(item, dishes)
            ]
            if not matched:
                names = "、".join(dishes)
                return PlanningResult(
                    reply=f"这次没找到『{names}』的做法，要按现有食材给你推个类似做法吗？",
                    missing_fields=["dish_not_found"],
                )
            found = found.model_copy(
                update={"data": found.data.model_copy(update={"items": matched})}
            )
        ledger = receipt = persist_generation = None
        if self.workflow.web is not None:
            # ledger/generation 属于任务级账本：跨轮次与崩溃恢复都沿同一操作标识。
            ledger, receipt = self.web_store.load(
                meal.request.task_id, context.context_id, meal.scope.input_version
            )
            persist_generation = lambda record: self.web_store.save_generation(  # noqa: E731
                meal.request.task_id,
                context.context_id,
                meal.scope.input_version,
                record,
            )
        try:
            output = self.workflow.run(
                meal,
                context,
                found.data,
                mode=control.mode,
                innovation=control.innovation,
                ledger=ledger,
                receipt=receipt,
                persist_generation=persist_generation,
            )
        except ValueError as exc:
            if "CANDIDATE_GENERATION_FAILED" in str(exc):
                # 生成模型两次都不合规时的确定性兜底：直接用本轮检索候选拼方案，
                # 不再把整轮判失败（检索候选天然在复核授权范围内）。
                options = []
                for candidate in found.data.items[:2]:
                    recipe = candidate.recipe or {}
                    title = recipe.get("name")
                    steps = recipe.get("step") or []
                    materials = recipe.get("materials") or []
                    if not isinstance(title, str) or not steps:
                        continue
                    options.append(
                        MealOption(
                            option_id=candidate.recipe_id,
                            mode="new",
                            title=title,
                            ingredients=[
                                Ingredient(
                                    name=item.get("name"),
                                    quantity=None,
                                    unit=None,
                                )
                                for item in materials
                                if isinstance(item, dict) and item.get("name")
                            ],
                            steps=[str(step) for step in steps][:50],
                            source_refs=[candidate.recipe_id],
                        )
                    )
                if options:
                    return PlanningResult(
                        reply="按现有食材给你两个简单方案，缺的料单列成补购。",
                        proposal=ProposalCreate(
                            kind="meal",
                            payload=MealPayload(
                                options=options,
                                recommended_option_id=options[0].option_id,
                            ),
                            sources=[
                                SourceRef(
                                    source_ref=option.option_id,
                                    kind="knowledge",
                                    title=option.title,
                                    observed_at=datetime.now(UTC),
                                )
                                for option in options
                            ],
                            expected_versions=context.versions,
                        ),
                    )
                return PlanningResult(
                    reply="这次没凑出合适方案。要不要我按现有食材给你个最简单的做法？",
                    missing_fields=["meal_generation"],
                )
            raise
        if learning is not None:
            self._apply_night_rank(meal, state, output, learning, scope, planner.policy)
        state["meal"] = output
        if output.get("extension") is not None:
            try:
                import json as _json
                import os as _os

                from fridge_agents.planning.meal_evidence import (
                    ExtensionResult as _ExtensionResult,
                )

                extension = _ExtensionResult.model_validate(output["extension"])
                counts: dict[str, int] = {}
                for issue in extension.issues:
                    counts[f"{issue.severity}:{issue.code}"] = (
                        counts.get(f"{issue.severity}:{issue.code}", 0) + 1
                    )
                with open(
                    _os.environ.get(
                        "AGENTFRIDGE_MEAL_DEBUG_LOG", "/app/data/meal-debug.log"
                    ),
                    "a",
                    encoding="utf-8",
                ) as log:
                    log.write(
                        _json.dumps(
                            {
                                "request": value.request.request_id,
                                "candidates": len(extension.candidates),
                                "issues": counts,
                            },
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
            except Exception:  # noqa: BLE001 -- 诊断日志失败不影响主流程
                pass
        # 常规候选全被库存筛掉时先问一次“还有别的食材吗”，不要直接拒绝出方案。
        if (
            output["conventional"] is None
            and not state.get("meal_inventory_asked")
        ):
            state["meal_inventory_asked"] = True
            return PlanningResult(
                reply=(
                    "先确认一下：冰箱里还有别的食材吗？有的话直接告诉我（比如鸡蛋、青菜）；"
                    "没有的话我就按补购清单给你方案。"
                ),
                missing_fields=["meal_inventory"],
            )
        if output["extension"] is not None:
            from fridge_agents.planning.meal_evidence import ExtensionResult

            extension = ExtensionResult.model_validate(output["extension"])
            if extension.candidates:
                dishes = MealPlanner.conditions(meal).dishes
                if dishes:
                    matched = _filter_named_dish_candidates(
                        extension.candidates, dishes
                    )
                    if not matched:
                        names = "、".join(dishes)
                        return PlanningResult(
                            reply=f"这次没找到『{names}』的做法，要按现有食材给你推个类似做法吗？",
                            missing_fields=["dish_not_found"],
                        )
                    extension = extension.model_copy(update={"candidates": matched})
            if not extension.candidates:
                retrieval = (
                    self._retrieval_fallback(found, context, meal)
                    if state.get("interview") is None
                    else None
                )
                if retrieval is not None:
                    return retrieval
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
                reasons = {
                    "CANDIDATE_FACTS_REQUIRED": "候选菜谱缺少份量或器具信息",
                    "INGREDIENT_QUANTITY_REQUIRED": "食材用量还不清楚",
                    "SHOPPING_QUANTITY_REQUIRED": "补购数量还没定",
                    "LOT_QUANTITY_REQUIRED": "库存批次的数量不确定",
                    "PREPARATION_CHECK_REQUIRED": "备料步骤还没核对完",
                    "meal_generation": "这次没凑出可确认的方案",
                    "UNBOUND_INGREDIENT": "有食材没对上库存记录",
                    "quantity": "有食材用量不清楚",
                    "inventory_quantity": "有库存数量不确定",
                }
                internal = {
                    "PREPARATION_CHECK_REQUIRED",
                    "SHOPPING_QUANTITY_REQUIRED",
                    "LOT_QUANTITY_REQUIRED",
                    "INGREDIENT_QUANTITY_REQUIRED",
                    "CANDIDATE_FACTS_REQUIRED",
                    "meal_generation",
                }
                if missing and all(code in internal for code in missing):
                    # 内部检查点失败不是用户缺项：不要问用户“补一句”，直接给兜底。
                    return PlanningResult(
                        reply="这次没凑出可确认的方案。要不要我按现有食材给你个最简单的做法？",
                        missing_fields=["meal_generation"],
                    )
                human = "；".join(
                    dict.fromkeys(
                        reasons.get(code, "补充一下食材用量或厨具就能继续")
                        for code in missing
                    )
                ) or "一些必要信息"
                if missing:
                    return PlanningResult(
                        reply=f"还差一些信息才能给方案：{human}。补一句就行。",
                        missing_fields=missing,
                    )
                options = [
                    MealOption(
                        option_id=candidate.candidate_id,
                        mode=candidate.mode,
                        title=candidate.title,
                        ingredients=candidate.ingredients,
                        additional_ingredients=candidate.additional_ingredients,
                        steps=[step.text for step in candidate.steps],
                        source_refs=[candidate.candidate_id],
                    )
                    for candidate in extension.candidates
                ]
                if not options:
                    return PlanningResult(
                        reply="这次没凑出合适方案。要不要我按现有食材给你个最简单的做法？",
                        missing_fields=["meal_generation"],
                    )
                return PlanningResult(
                    reply="已按本轮条件选出方案，做法保留原资料；补购项单列，营养未估算。",
                    proposal=ProposalCreate(
                        kind="meal",
                        payload=MealPayload(
                            options=options,
                            recommended_option_id=extension.recommended_candidate_id,
                        ),
                        sources=[
                            SourceRef(
                                source_ref=candidate.candidate_id,
                                kind="knowledge",
                                title=candidate.title,
                                observed_at=datetime.now(UTC),
                            )
                            for candidate in extension.candidates
                        ],
                        expected_versions=context.versions,
                    ),
                )
        if output["conventional"] is not None:
            return PlanningResult.model_validate(output["conventional"])
        return PlanningResult(reply="当前没有可确认菜谱，请补充食材或制作条件。")

    def _apply_night_rank(self, meal, state, output, learning, scope, policy):
        if output["extension"] is not None:
            domain = output["extension"]
            from fridge_agents.planning.meal_evidence import ExtensionResult

            options = ExtensionResult.model_validate(domain).candidates
            key = "candidates"
            recommendation = "recommended_candidate_id"
        elif output["conventional"] is not None:
            proposal = PlanningResult.model_validate(output["conventional"]).proposal
            if proposal is None or not isinstance(proposal.payload, MealPayload):
                return
            domain = output["conventional"]["proposal"]["payload"]
            options = proposal.payload.options
            key = "options"
            recommendation = "recommended_option_id"
        else:
            return
        if not options or (key == "candidates" and not domain["evidence"]):
            return
        try:
            ordered, evidence = self.night_learning.rank(
                meal, options, learning, scope, policy
            )
        except (AgentFailure, OSError, ValueError, TypeError):
            return
        if not evidence:
            return
        domain[key] = [option.model_dump(mode="json") for option in ordered]
        if key == "candidates":
            domain["evidence"]["candidates"] = domain[key]
        domain[recommendation] = (
            ordered[0].option_id if key == "options" else ordered[0].candidate_id
        )
        state["night_consumption"] = {
            "context_id": learning.context_id,
            "profile_version": learning.profile_version,
            "learning_version": learning.learning_version,
            "options": evidence,
        }


def build_planning_services(
    model,
    read_context,
    workflow,
    search,
    *,
    clock=lambda: datetime.now(UTC),
    night_learning=None,
    refresh_read_context=None,
    **services,
):
    """显式装配，无 fixture、默认凭据或隐式生产启用。"""
    return MainServices(
        router=PlanningIntentRouter(model, clock=clock),
        planning=PlanningIntegration(
            model,
            read_context,
            workflow,
            search,
            night_learning=night_learning,
            refresh_read_context=refresh_read_context,
            clock=clock,
        ),
        **services,
    )
