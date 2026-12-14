"""#74：固定模型/端口的主图集成验收，不计为真实平台调用。"""

import json
import os
import subprocess
import sys
from copy import deepcopy
from dataclasses import replace
from datetime import date
from pathlib import Path

import httpx
import pytest
from fridge_agents.deploy.planning_services import MealWebStore
from fridge_agents.deploy.tavily_web import TavilyWebClient
from fridge_agents.orchestration.checkpoints import FileCheckpointSaver
from fridge_agents.orchestration.main import MainInput, MainReply
from fridge_agents.orchestration.meal import RecipeSearchData, ScopedRead
from fridge_agents.orchestration.runtime import AgentRuntime
from fridge_agents.orchestration.tools import build_orchestration_tools
from fridge_agents.planning.integration import (
    PlanningContext,
    PlanningIntegration,
    _filter_named_dish_candidates,
    _title_matches_dishes,
    build_planning_services,
)
from fridge_agents.planning.conditions_model import ConditionExtraction, _to_conditions
from fridge_agents.planning.intent import PlanningIntent, PlanningIntentRouter
from fridge_agents.planning.interview import (
    InterviewExtraction,
    InterviewState,
    SupervisorReading,
)
from fridge_agents.planning.meal_evidence import CandidateBatch
from fridge_agents.planning.meal_extensions import (
    MealExtensionPlanner,
    MealPlanningWorkflow,
)
from fridge_agents.planning.web_recipes import WebExplorer, WebPolicy
from fridge_agents.planning.night.learning_v2 import (
    Everyday,
    LearningDelta,
    Projection,
    RecordRef,
    Target,
)
from fridge_agents.planning.night.production import (
    LearningReadResult,
    MealLearningScope,
    NightLearningCommit,
    NightLearningPorts,
    NightLearningReceipt,
)
from fridge_bridge.business import ContextResult, HealthChanges
from langchain_core.runnables import RunnableLambda
from test_c_planning import NOW

pytest_plugins = ["test_c_planning"]


@pytest.mark.parametrize("result_kind", ["compatible", "retry", "stale", "unavailable"])
def test_production_meal_reads_t01_and_learning_before_soft_rank(
    c_input, c_context, c_found, result_kind
):
    events = []
    c_found.items.append(c_found.items[0].model_copy(update={"recipe_id": "easier"}))
    value = main_value(c_input, "安排晚饭", route="meal")
    value.conditions["c_planning"]["recipe_facts"]["easier"] = deepcopy(
        value.conditions["c_planning"]["recipe_facts"]["recipe-egg"]
    )
    subject = Target(object_id="recipe-egg", label="三口锅", axis="effort")
    calls = []

    def read(meal, role, request):
        events.append({"learning": role})
        assert meal.scope == value.scope and request.context_id == c_context.context_id
        calls.append(request)
        if result_kind == "unavailable":
            raise TimeoutError("read timed out")
        stale = result_kind == "stale" or (result_kind == "retry" and len(calls) == 1)
        return LearningReadResult(
            context_id=request.context_id,
            profile_version=request.expected_profile_version + int(stale),
            learning_version=8,
            effective_dates=(date(2026, 11, 21), date(2026, 11, 22)),
            candidates=(
                Projection(
                    candidate_id="effort",
                    target=subject,
                    scope=Everyday(),
                    subject_id=None,
                    state="active",
                    stance="against",
                    support=(RecordRef(record_id="feedback", revision=1),),
                ),
            ),
        )

    services = offline_services(c_context, c_found, events)
    engine = runtime(services)
    services.planning.night_learning = NightLearningPorts(
        lambda meal: MealLearningScope(planned_on=date(2026, 11, 24)),
        read,
        lambda meal, option: (subject,) if option.option_id == "recipe-egg" else (),
    )
    engine.plan(value)
    saved = engine.main.get_state(engine.config(value)).values["planning_state"]
    payload = saved["meal"]["conventional"]["proposal"]["payload"]
    learned = result_kind in {"compatible", "retry"}
    assert payload["recommended_option_id"] == ("easier" if learned else "recipe-egg")
    assert {item["option_id"] for item in payload["options"]} == {
        "easier",
        "recipe-egg",
    }
    assert [item for item in events if "read" in item or "learning" in item] == [
        {"read": value.request.request_id},
        {"learning": "meal"},
    ] * (2 if result_kind in {"retry", "stale"} else 1)
    if learned:
        assert saved["night_consumption"]["learning_version"] == 8
        assert saved["night_consumption"]["options"]["recipe-egg"]["candidate_ids"] == [
            "effort"
        ]
    else:
        assert "night_consumption" not in saved


def test_health_question_resumes_on_same_main_task(
    c_input, c_context, c_found, tmp_path
):
    events = []
    value = main_value(c_input, "安排晚饭", route="composite")
    services = offline_services(c_context, c_found, events)

    def read(meal, role, request):
        events.append({"learning": role, "subject_id": request.subject_id})
        return LearningReadResult(
            context_id=request.context_id,
            profile_version=request.expected_profile_version,
            learning_version=8,
            taste_conflict=True,
        )

    services.planning.night_learning = NightLearningPorts(
        lambda meal: MealLearningScope(
            planned_on=date(2026, 11, 24),
            subject_id="person-a" if meal.request.query == "按甲的口味" else None,
        ),
        read,
        lambda meal, option: (),
    )
    first = runtime(services, tmp_path).plan(value)
    assert first.stage == "waiting_user" and "按谁" in first.reply
    resumed = runtime(services, tmp_path).resume(
        value, reply_to(value, 2, "按甲的口味")
    )
    assert resumed.stage == "draft"
    assert {"learning": "meal", "subject_id": "person-a"} in events


def test_t07_retire_last_support_and_original_receipt_binding():
    command = NightLearningCommit(
        operation_id="op-night-retire-fish",
        batch_id="night-20261206-01",
        snapshot_ref="workset-20261206-01",
        expected_profile_version=12,
        expected_learning_version=7,
        delta=LearningDelta(retire_ids=("pref-fish",), effective_dates=()),
    )
    receipt = NightLearningReceipt(
        operation_id=command.operation_id,
        batch_id=command.batch_id,
        outcome="changed",
        profile_version=12,
        learning_version=8,
        retired_ids=("pref-fish",),
        effective_dates=(),
        effective_day_count=0,
    )
    assert command.model_dump(mode="json")["delta"]["effective_dates"] == []
    # 模拟提交成功、响应丢失。读回执使用原操作及请求摘要。
    recorded = {(command.operation_id, command.request_digest()): receipt}
    assert (
        recorded[(command.operation_id, command.request_digest())].verify(command)
        == receipt
    )
    no_change = command.model_copy(update={"delta": None})
    assert (no_change.operation_id, no_change.request_digest()) not in recorded
    with pytest.raises(ValueError):
        receipt.verify(no_change)


def offline_services(context, found, events):
    def fact(fid, mid, field, value, quote, scope, *, action="set", clear=False, supersedes=()):
        return {
            "fact_id": fid,
            "message_id": mid,
            "field": field,
            "value": value,
            "quote": quote,
            "certainty": "certain",
            "action": action,
            "scope": scope,
            "clear": clear,
            "supersedes": list(supersedes),
        }

    def model(schema, instruction, data):
        if schema is SupervisorReading:
            # 固定模型：主管判读只看原话，用最朴素的规则代替真实模型，不代表生产判断质量。
            events.append({"reading": data["text"]})
            readings = {
                "只适用于我": {"verdict": "revise", "scope": "personal"},
                "确认": {"verdict": "confirm", "scope": "unknown"},
                "行": {"verdict": "confirm", "scope": "unknown"},
                "好": {"verdict": "confirm", "scope": "unknown"},
                "嗯": {"verdict": "confirm", "scope": "unknown"},
                "是的": {"verdict": "confirm", "scope": "unknown"},
                "对": {"verdict": "confirm", "scope": "unknown"},
                "行，就这么记吧": {"verdict": "confirm", "scope": "unknown"},
                "全家少油": {"verdict": "revise", "scope": "family"},
                "记住：我们全家都不吃香菜": {"verdict": "revise", "scope": "family"},
            }
            return schema(**readings.get(data["text"], {"verdict": "revise", "scope": "unknown"}))
        events.append({"model": schema.__name__, "data": deepcopy(data)})
        if schema is PlanningIntent:
            return schema(intent="composite", quote=data["query"])
        if schema is CandidateBatch:
            return schema(candidates=[])
        assert schema is InterviewExtraction
        text, mid = data["text"], data["message_id"]
        outputs = {
            "开始": {"intent": "profile", "facts": [], "question": {"key": "taste", "text": "喜欢什么口味？"}},
            "我喜欢清淡": {"intent": "profile", "facts": [fact("taste-fact", mid, "preferences", "清淡", text, "personal")]},
            "全家少油": {"intent": "profile", "facts": [fact("family-" + mid, mid, "preferences", "少油", text, "family")]},
            "记住：我们全家都不吃香菜": {"intent": "profile", "facts": [fact("family-" + mid, mid, "excluded_foods", "香菜", "我们全家都不吃香菜", "family")]},
            "这顿不要鸡蛋": {"intent": "profile", "facts": [fact("current-" + mid, mid, "excluded_foods", "鸡蛋", text, "current")]},
            "清淡": {"intent": "profile", "facts": [fact("current-" + mid, mid, "preferences", "清淡", text, "current")]},
            "清空这顿饭的忌口": {
                "intent": "correct",
                "facts": [
                    fact(
                        "clear-" + mid, mid, "excluded_foods", "已清除",
                        "清空这顿饭的忌口", "current",
                        action="clear", clear=True, supersedes=["current-request-c"],
                    )
                ],
            },
            "这顿不要鸡蛋，补问": {"intent": "profile", "facts": [fact("current-" + mid, mid, "excluded_foods", "鸡蛋", "这顿不要鸡蛋", "current")], "question": {"key": "more", "text": "还需要补充什么？"}},
            "全家少油，这顿不要鸡蛋": {"intent": "profile", "facts": [fact("family-" + mid, mid, "preferences", "少油", "全家少油", "family"), fact("current-" + mid, mid, "excluded_foods", "鸡蛋", "这顿不要鸡蛋", "current")]},
            "全家少油，补问": {"intent": "profile", "facts": [fact("family-" + mid, mid, "preferences", "少油", "全家少油", "family")], "question": {"key": "more", "text": "还需要补充什么？"}},
            "我一家子都不吃": {"intent": "profile", "facts": [], "question": {"key": "scope-again", "text": "是整家都不吃香菜，还是还包含别的食材？"}},
            "测试意图": {"intent": "profile", "facts": []},
        }
        return schema(**outputs.get(text, {"intent": "profile", "facts": []}))

    def read(value):
        events.append({"read": value.request.request_id})
        return PlanningContext(
            scope=value.scope, data=context, default_reference=["参考值不当作明确设置"]
        )

    def search(value, query):
        events.append(
            {
                "search": value.request.request_id,
                "conditions": deepcopy(value.conditions),
                "profile": context.profile.model_dump(mode="json"),
            }
        )
        return ScopedRead[RecipeSearchData](scope=value.scope, data=found)

    workflow = MealPlanningWorkflow(MealExtensionPlanner(model, clock=lambda: NOW))
    return build_planning_services(model, read, workflow, search, clock=lambda: NOW)


def runtime(services, location=None):
    unused = RunnableLambda(lambda value: {})
    tools = build_orchestration_tools(unused, unused)
    return AgentRuntime(
        tools,
        services,
        clock=lambda: NOW,
        checkpointer=FileCheckpointSaver(location) if location else None,
    )


def main_value(c_input, query, *, route="auto"):
    return MainInput(
        request=c_input.request.model_copy(update={"query": query}),
        scope=c_input.scope.model_copy(update={"input_version": 0}),
        conditions=deepcopy(c_input.conditions),
        route=route,
    )


def reply_to(value, n, text, **extra):
    return MainReply(
        request=value.request.model_copy(
            update={
                "request_id": f"reply-{n}",
                "invocation_id": f"invocation-{n}",
                "reply_to_request_id": value.request.request_id,
                "query": text,
            }
        ),
        scope=value.scope.model_copy(
            update={"input_version": value.scope.input_version + 1}
        ),
        **extra,
    )


def zero_context(context):
    context.versions.profile_version = 0
    return context


def test_extension_candidates_require_requested_title_and_accept_alias():
    from types import SimpleNamespace

    candidates = [
        SimpleNamespace(title="咖喱饭"),
        SimpleNamespace(title="西红柿炒鸡蛋"),
    ]
    matched = _filter_named_dish_candidates(candidates, ["番茄炒蛋"])
    assert [candidate.title for candidate in matched] == ["西红柿炒鸡蛋"]
    assert not _filter_named_dish_candidates(candidates[:1], ["番茄炒蛋"])


def test_named_dish_title_match_supports_chinese_aliases():
    assert _title_matches_dishes("西红柿炒鸡蛋", ["番茄炒蛋"])
    assert _title_matches_dishes("青菜泡饭", ["菜泡饭"])
    assert not _title_matches_dishes("咖喱饭", ["番茄炒蛋"])


def test_condition_extraction_exports_named_dishes():
    conditions = _to_conditions(
        ConditionExtraction(dishes=["番茄炒蛋", "青椒炒蛋"])
    )
    assert conditions["c_planning"]["dishes"] == ["番茄炒蛋", "青椒炒蛋"]


def test_named_dish_filters_unrelated_recall(c_input, c_context, c_found):
    unrelated = c_found.items[0].model_copy(
        update={
            "recipe_id": "recipe-curry",
            "recipe": {
                **c_found.items[0].recipe,
                "name": "咖喱饭",
            },
        }
    )
    c_found.items.insert(0, unrelated)
    value = main_value(c_input, "就做番茄炒蛋", route="meal")
    value.conditions["c_planning"]["dishes"] = ["番茄炒蛋"]
    events = []

    branch = offline_services(c_context, c_found, events).planning(value, "meal", {})

    assert branch.result.proposal is not None
    assert [option.title for option in branch.result.proposal.payload.options] == [
        "番茄炒蛋"
    ]


def test_named_dish_without_matching_recall_returns_actionable_reply(
    c_input, c_context, c_found
):
    value = main_value(c_input, "想吃青椒炒蛋", route="meal")
    value.conditions["c_planning"]["dishes"] = ["青椒炒蛋"]
    events = []

    branch = offline_services(c_context, c_found, events).planning(value, "meal", {})

    assert branch.result.proposal is None
    assert branch.result.missing_fields == ["dish_not_found"]
    assert branch.result.reply == (
        "这次没找到『青椒炒蛋』的做法，要按现有食材给你推个类似做法吗？"
    )


def test_default_zero_two_answers_restart_and_exact_receipt_replay(
    c_input, c_context, c_found, tmp_path
):
    context = zero_context(c_context)
    value = main_value(c_input, "开始")
    events = []
    services = offline_services(context, c_found, events)
    first = runtime(services, tmp_path).plan(value)
    assert first.stage == "waiting_user"
    r2 = reply_to(value, 2, "我喜欢清淡")
    second = runtime(services, tmp_path).resume(value, r2)
    assert second.stage == "waiting_user" and "全家" in second.reply
    v2 = value.model_copy(update={"request": r2.request, "scope": r2.scope})
    r3 = reply_to(v2, 3, "只适用于我")
    third = runtime(services, tmp_path).resume(value, r3)
    assert third.stage == "draft"
    current = runtime(services, tmp_path)
    state = current.main.get_state(current.config(value)).values
    assert state["routes"] == ["health", "meal"]
    snapshot = state["planning_state"]
    assert len(snapshot["interview"]["messages"]) == 3
    assert snapshot["interview"]["profile_version"] == 0
    assert snapshot["interview"]["last_input_version"] == 3
    assert snapshot["turns"][value.request.request_id]["scope"]["input_version"] == 0
    assert snapshot["interview"]["scope_confirmations"][0]["scope"] == "personal"
    before = len(events)
    assert current.plan(value) == first
    assert current.resume(value, r2) == second
    assert current.resume(value, r3) == third
    assert len(events) == before
    assert [e["model"] for e in events if "model" in e] == [
        "PlanningIntent",
        "InterviewExtraction",
        "InterviewExtraction",
    ]
    assert len([e for e in events if "read" in e]) == 4
    assert len([e for e in events if "search" in e]) == 1
    with pytest.raises(ValueError, match="TASK_INPUT_CONFLICT"):
        current.resume(
            value,
            r3.model_copy(
                update={
                    "request": r3.request.model_copy(update={"query": "同ID换内容"})
                }
            ),
        )


def test_meal_keeps_task_conditions_without_applying_unconfirmed_family_diff(
    c_input, c_context, c_found
):
    value = main_value(c_input, "全家少油，这顿不要鸡蛋")
    events = []
    services = offline_services(zero_context(c_context), c_found, events)
    result = runtime(services).plan(value)
    assert result.error is None
    searched = next(e for e in events if "search" in e)
    assert searched["conditions"]["c_planning"]["excluded_foods"] == ["鸡蛋"]
    assert searched["conditions"]["c_planning"]["preferences"] == []
    assert searched["profile"]["explicit"] is None
    health = services.planning(value, "health", {}).snapshot
    assert health["interview"]["preview"]["changes"]["preferences"] == ["少油"]
    later = value.model_copy(
        update={
            "request": value.request.model_copy(
                update={
                    "request_id": "later",
                    "invocation_id": "later-call",
                    "query": "清淡",
                }
            ),
            "scope": value.scope.model_copy(update={"input_version": 1}),
        }
    )
    with pytest.raises(ValueError, match="CURRENT_HEALTH_REQUIRED"):
        services.planning(later, "meal", health)
    refreshed = services.planning(later, "health", health).snapshot
    branch = services.planning(later, "meal", refreshed)
    assert branch.result.proposal is None
    effective = next(
        event["conditions"]["c_planning"]
        for event in reversed(events)
        if "search" in event
    )
    assert effective["excluded_foods"] == ["鸡蛋"]
    assert effective["preferences"] == ["清淡"]
    assert value.conditions == c_input.conditions

    new_task = MainInput(
        request=value.request.model_copy(
            update={"task_id": "new-meal", "query": "清淡"}
        ),
        scope=value.scope.model_copy(update={"task_id": "new-meal"}),
        conditions=deepcopy(c_input.conditions),
        route="composite",
    )
    clean = runtime(services).plan(new_task)
    assert clean.stage == "draft"
    assert events[-1]["conditions"]["c_planning"]["excluded_foods"] == []


def test_explicit_current_clear_does_not_clear_family(
    c_input, c_context, c_found, tmp_path
):
    events = []
    context = zero_context(c_context)
    context.profile.explicit = HealthChanges(excluded_foods=["虾"])
    services = offline_services(context, c_found, events)
    value = main_value(c_input, "这顿不要鸡蛋，补问")
    first = runtime(services, tmp_path).plan(value)
    assert first.stage == "waiting_user"
    answer = reply_to(value, 2, "清空这顿饭的忌口")
    result = runtime(services, tmp_path).resume(value, answer)
    assert result.stage == "draft", result.reply
    searched = next(event for event in events if "search" in event)
    assert searched["conditions"]["c_planning"]["excluded_foods"] == []
    assert searched["profile"]["explicit"]["excluded_foods"] == ["虾"]


def test_version_refresh_asks_new_conflict_without_consuming_old_answer(
    c_input, c_context, c_found, tmp_path
):
    events = []
    context = zero_context(c_context)
    services = offline_services(context, c_found, events)
    value = main_value(c_input, "全家少油，补问", route="composite")
    assert runtime(services, tmp_path).plan(value).stage == "waiting_user"
    context.versions.profile_version = 1
    context.profile.explicit = HealthChanges(preferences=["微辣"])
    answer = reply_to(value, 2, "清淡")
    second = runtime(services, tmp_path).resume(value, answer)
    assert second.stage == "waiting_user" and "版本已变化" in second.reply
    state = runtime(services, tmp_path)
    saved = state.main.get_state(state.config(value)).values["planning_state"]
    assert saved["interview"]["profile_version"] == 1
    assert saved["interview"]["current_conditions"] == {}
    assert answer.request.request_id not in saved["interview"]["messages"]
    assert saved["turns"][answer.request.request_id]["request"]["query"] == "清淡"
    assert len([e for e in events if e.get("model") == "InterviewExtraction"]) == 1
    assert not any("search" in e for e in events)


def test_confirm_after_preview_creates_health_proposal_without_extra_model(
    c_input, c_context, c_found
):
    """预览之后确认必须直接落提案，而不是再问“你想确认哪一项”。"""
    events = []
    services = offline_services(zero_context(c_context), c_found, events)
    value = main_value(c_input, "全家少油", route="health")
    preview = services.planning(value, "health", {})
    assert preview.result.proposal is None
    assert "家庭画像待确认预览" in preview.result.reply

    confirm = value.model_copy(
        update={
            "request": value.request.model_copy(
                update={
                    "request_id": "confirm",
                    "invocation_id": "confirm-call",
                    "query": "确认",
                }
            ),
            "scope": value.scope.model_copy(update={"input_version": 1}),
        }
    )
    done = services.planning(confirm, "health", preview.snapshot)
    proposal = done.result.proposal
    assert proposal is not None and proposal.kind == "health"
    assert proposal.payload.changes.model_dump()["preferences"] == ["少油"]
    assert [e["model"] for e in events if "model" in e] == ["InterviewExtraction"]
    assert done.snapshot["health_binding"]["request_id"] == "confirm"
    # 确认这一轮本身作为来源，而不是复用上一轮的旧消息。
    assert proposal.sources[0].source_ref == "confirm"


def test_supervisor_reading_confirms_preview_without_any_keyword(c_input, c_context, c_found):
    """确认由主管判读决定：旧实现的关键词表认不出这句，也照样落库。"""
    events = []
    services = offline_services(zero_context(c_context), c_found, events)
    value = main_value(c_input, "记住：我们全家都不吃香菜", route="health")
    first = services.planning(value, "health", {})
    assert "饮食限制：香菜" in first.result.reply

    again = value.model_copy(
        update={
            "request": value.request.model_copy(
                update={
                    "request_id": "again",
                    "invocation_id": "again-call",
                    "query": "行，就这么记吧",
                }
            ),
            "scope": value.scope.model_copy(update={"input_version": 1}),
        }
    )
    second = services.planning(again, "health", first.snapshot)
    proposal = second.result.proposal
    assert proposal is not None and proposal.kind == "health"
    assert proposal.payload.changes.model_dump() == {"excluded_foods": ["香菜"]}
    assert {"reading": "行，就这么记吧"} in events


def test_preview_reaffirmation_repeats_preview_instead_of_reasking(
    c_input, c_context, c_found
):
    """截图第 2 幕的端到端复现：预览已给出，用户又说“我一家子都不吃”。"""
    events = []
    services = offline_services(zero_context(c_context), c_found, events)
    value = main_value(c_input, "记住：我们全家都不吃香菜", route="health")
    first = services.planning(value, "health", {})
    assert "家庭画像待确认预览" in first.result.reply
    assert "饮食限制：香菜" in first.result.reply

    again = value.model_copy(
        update={
            "request": value.request.model_copy(
                update={
                    "request_id": "again",
                    "invocation_id": "again-call",
                    "query": "我一家子都不吃",
                }
            ),
            "scope": value.scope.model_copy(update={"input_version": 1}),
        }
    )
    second = services.planning(again, "health", first.snapshot)
    assert "家庭画像待确认预览" in second.result.reply
    assert "以上内容与上一轮一致" in second.result.reply
    assert second.result.missing_fields == []
    # 模型准备的“再确认一次范围”没有送到用户面前，也没有被当成新问题挂起。
    assert "还是还包含别的食材" not in second.result.reply
    assert second.snapshot["interview"]["pending_question"] is None
    assert second.snapshot["interview"]["next_action"] == "preview"


def test_confirm_with_nothing_to_write_answers_instead_of_repeating_preview(
    c_input, c_context, c_found
):
    events = []
    services = offline_services(zero_context(c_context), c_found, events)
    value = main_value(c_input, "开始", route="health")
    first = services.planning(value, "health", {})
    assert first.snapshot["interview"]["next_action"] == "ask"
    answered = value.model_copy(
        update={
            "request": value.request.model_copy(
                update={
                    "request_id": "skip-taste",
                    "invocation_id": "skip-call",
                    "query": "确认",
                    "reply_to_request_id": value.request.request_id,
                }
            ),
            "scope": value.scope.model_copy(update={"input_version": 1}),
        }
    )
    result = services.planning(answered, "health", first.snapshot)
    # 还有待回答的问题时不把“确认”当成落库信号，而是把原问题摆回去，不整轮失败。
    assert result.result.proposal is None
    assert "喜欢什么口味" in result.result.reply


@pytest.mark.parametrize(
    "fault", ["scope", "context", "version", "no_version_change", "deadline"]
)
def test_trusted_read_and_deadline_fail_closed(c_input, c_context, c_found, fault):
    events = []
    services = offline_services(zero_context(c_context), c_found, events)
    value = main_value(c_input, "全家少油", route="health")
    prior = services.planning(value, "health", {}).snapshot
    later = value.model_copy(
        update={
            "request": value.request.model_copy(
                update={
                    "request_id": "next",
                    "invocation_id": "next-call",
                    "query": "清淡",
                }
            ),
            "scope": value.scope.model_copy(update={"input_version": 1}),
        }
    )
    if fault == "scope":
        services.planning.read_context = lambda v: PlanningContext(
            scope=v.scope.model_copy(update={"household_id": "foreign"}), data=c_context
        )
    elif fault == "context":
        c_context.context_id = "foreign"
    elif fault == "version":
        c_context.versions.profile_version = None
    elif fault == "no_version_change":
        c_context.profile.explicit = HealthChanges(preferences=["微辣"])
    else:
        services.planning.clock = lambda: later.request.execution_not_after
    before = len([e for e in events if "model" in e])
    with pytest.raises(ValueError):
        services.planning(later, "health", prior)
    assert len([e for e in events if "model" in e]) == before


def test_single_wait_point_rejects_foreign_and_old_reply(
    c_input, c_context, c_found, tmp_path
):
    services = offline_services(zero_context(c_context), c_found, [])
    value = main_value(c_input, "开始")
    engine = runtime(services, tmp_path)
    engine.plan(value)
    assert engine.main.get_state(engine.config(value)).next == ("wait_for_reply",)
    reply = reply_to(value, 2, "我喜欢清淡")
    foreign = reply.model_copy(
        update={"scope": reply.scope.model_copy(update={"household_id": "foreign"})}
    )
    with pytest.raises(ValueError):
        engine.resume(value, foreign)
    engine.resume(value, reply)
    old = reply_to(value, 3, "只适用于我")
    with pytest.raises(ValueError):
        engine.resume(value, old)
    assert engine.main.get_state(engine.config(value)).next == ("wait_for_reply",)


@pytest.mark.parametrize(
    "initial, exclusions", [("开始", []), ("这顿不要鸡蛋，补问", ["鸡蛋"])]
)
def test_real_process_restart_uses_saved_full_json(
    c_input, c_context, c_found, tmp_path, initial, exclusions
):
    bundle = tmp_path / "bundle.json"
    value = main_value(c_input, initial)
    r2 = reply_to(value, 2, "我喜欢清淡")
    v2 = value.model_copy(update={"request": r2.request, "scope": r2.scope})
    r3 = reply_to(v2, 3, "只适用于我")
    bundle.write_text(
        json.dumps(
            {
                "input": value.model_dump(mode="json"),
                "context": zero_context(c_context).model_dump(mode="json"),
                "found": c_found.model_dump(mode="json"),
                "replies": [r2.model_dump(mode="json"), r3.model_dump(mode="json")],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    env = {**os.environ, "PYTHONUTF8": "1"}
    outputs = []
    for step in (0, 1, 2, 2):
        process = subprocess.run(
            [sys.executable, __file__, "--worker", str(bundle), str(step)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=45,
            check=True,
        )
        outputs.append(json.loads(process.stdout))
    stages = [o["response"]["stage"] for o in outputs]
    # 前两轮固定是补问；后续是否直接成稿取决于扩展候选是否为空，
    # 但至少不能整轮失败，且重放结果一致。
    assert stages[:2] == ["waiting_user", "waiting_user"]
    assert stages[3] == stages[2]
    assert stages[2] in {"complete", "draft", "waiting_user"}
    assert outputs[2]["snapshot"] == outputs[3]["snapshot"]
    assert outputs[3]["events"] == []
    searched = next(e for e in outputs[2]["events"] if "search" in e)
    assert searched["conditions"]["c_planning"]["excluded_foods"] == exclusions
    assert len(outputs[2]["snapshot"]["interview"]["messages"]) == 3
    InterviewState.model_validate(outputs[2]["snapshot"]["interview"])


@pytest.mark.parametrize(
    "intent,routes",
    [
        ("consult", ["health"]),
        ("profile", ["health"]),
        ("meal", ["meal"]),
        ("composite", ["health", "meal"]),
        ("query", ["query"]),
        ("clarify", ["health"]),
    ],
)
def test_structured_router_reaches_real_main_nodes(
    c_input, c_context, c_found, intent, routes
):
    events = []
    services = offline_services(zero_context(c_context), c_found, events)
    original = services.planning.interview.model

    def model(schema, instruction, data):
        if schema is PlanningIntent:
            return schema(
                intent=intent,
                quote=data["query"],
                question="你想做什么？" if intent == "clarify" else None,
            )
        if schema is InterviewExtraction and intent == "consult":
            return schema(intent="consult", answer="这是咨询回复，不要求建档。")
        return original(schema, instruction, data)

    services.planning.interview.model = model
    engine = runtime(
        replace(services, router=PlanningIntentRouter(model, clock=lambda: NOW))
    )
    value = main_value(c_input, "测试意图")
    response = engine.plan(value)
    assert response.error is None
    saved = engine.main.get_state(engine.config(value)).values
    assert saved["routes"] == routes
    if intent == "consult":
        assert saved["planning_state"]["interview"]["preview"] is None
        assert response.stage == "complete"


@pytest.mark.parametrize("version_changed", [True, False])
def test_context_refresh_between_health_and_meal_blocks_old_conditions(
    c_input, c_context, c_found, version_changed
):
    services = offline_services(zero_context(c_context), c_found, [])
    value = main_value(c_input, "这顿不要鸡蛋", route="composite")
    saved = services.planning(value, "health", {}).snapshot
    if version_changed:
        c_context.versions.profile_version = 1
    else:
        c_context.profile.explicit = HealthChanges(preferences=["微辣"])
    with pytest.raises(ValueError, match="CURRENT_HEALTH_REQUIRED"):
        services.planning(value, "meal", saved)


def test_recovery_revalidates_evidence_and_duplicate_identity(
    c_input, c_context, c_found
):
    services = offline_services(zero_context(c_context), c_found, [])
    value = main_value(c_input, "全家少油", route="health")
    saved = services.planning(value, "health", {}).snapshot
    altered = deepcopy(saved)
    altered["interview"]["facts"][0]["quote"] = "模型编造的原话"
    with pytest.raises(ValueError):
        services.planning(value, "health", altered)
    with pytest.raises(ValueError, match="TASK_INPUT_CONFLICT"):
        services.planning(
            value.model_copy(
                update={"request": value.request.model_copy(update={"query": "偷换"})}
            ),
            "health",
            saved,
        )
    with pytest.raises(ValueError, match="TASK_INPUT_CONFLICT"):
        services.planning(
            value.model_copy(
                update={
                    "request": value.request.model_copy(update={"request_id": "new"})
                }
            ),
            "health",
            saved,
        )


def test_pause_resume_uses_main_wait_only(c_input, c_context, c_found, tmp_path):
    value = main_value(c_input, "开始", route="health")
    value.conditions["c_workflow"] = {"action": "pause"}
    services = offline_services(zero_context(c_context), c_found, [])
    engine = runtime(services, tmp_path)
    assert engine.plan(value).stage == "waiting_user"
    reply = reply_to(value, 2, "恢复", conditions={"c_workflow": {"action": "resume"}})
    assert engine.resume(value, reply).stage == "complete"
    saved = engine.main.get_state(engine.config(value)).values["planning_state"]
    assert saved["interview"]["next_action"] == "ready"
    assert saved["interview"]["base_profile"] is None


def test_deploy_opt_in_rejects_ambiguous_or_incomplete_adapters(
    c_input, c_context, c_found, monkeypatch
):
    from fridge_agents.deploy import factory
    from fridge_agents.deploy.settings import Settings, SettingsError
    from fridge_agents.orchestration.main import MainServices
    from test_deploy import base_env

    configured = Settings.from_env(
        base_env(AGENTFRIDGE_PLANNING_SERVICES="trusted:create")
    )
    assert configured.entry_flags["meal"]
    services = offline_services(zero_context(c_context), c_found, [])
    monkeypatch.setattr(factory, "instantiate", lambda target: services)
    assert factory._main_services(configured) is services
    monkeypatch.setattr(factory, "instantiate", lambda target: MainServices())
    with pytest.raises(SettingsError, match="含 planning"):
        factory._main_services(configured)


# --- ④ 正式装配：T01/RAG 替身 + Tavily MockTransport + 固定模型 -----------------


def web_workflow(model, store, handler, *, clock):
    """真实 Tavily 端口 + 真实 WebExplorer，只把 HTTP 传输换成 MockTransport。"""
    port = TavilyWebClient(
        "tvly-unit-test",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        clock=clock,
    )
    web = WebExplorer(
        port, persist=store.save_ledger, policy=WebPolicy(), clock=clock
    )
    return MealPlanningWorkflow(
        MealExtensionPlanner(model, preparation_port=None, clock=clock), web=web
    )


def test_meal_proposal_is_bound_to_this_round_context(c_input, c_context, c_found, tmp_path):
    store = MealWebStore(tmp_path)

    def model(*args):
        raise AssertionError("常规新菜路径不应触发生成模型")

    def read(value):
        return PlanningContext(scope=value.scope, data=c_context)

    def search(value, query):
        return ScopedRead[RecipeSearchData](scope=value.scope, data=c_found)

    workflow = web_workflow(
        model,
        store,
        lambda request: httpx.Response(200, json={"results": []}),
        clock=lambda: NOW,
    )
    planning = PlanningIntegration(
        model, read, workflow, search, web_store=store, clock=lambda: NOW
    )

    branch = planning(c_input, "meal", {})
    proposal = branch.result.proposal

    assert proposal.kind == "meal"
    assert proposal.expected_versions == c_context.versions
    assert branch.snapshot["meal"]["conventional"] is not None
    assert branch.snapshot["meal"]["web"] is None

    # 带 web 的工作流没有预算/回执账本就不是完整能力，装配阶段直接拒绝。
    with pytest.raises(ValueError, match="WEB_PERSISTENCE_REQUIRED"):
        PlanningIntegration(model, read, workflow, search, clock=lambda: NOW)


def test_web_expansion_uses_tavily_port_and_persists_ledger(
    c_input, c_context, c_found, tmp_path
):
    calls = []

    def handler(request):
        calls.append(request.url.path)
        if request.url.path == "/search":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {"url": "https://example.com/web-recipe", "title": "网页菜"}
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "url": "https://example.com/web-recipe",
                        "raw_content": "网页菜谱正文",
                    }
                ]
            },
        )

    def model(schema, instruction, data):
        assert schema is CandidateBatch
        return schema(candidates=[])

    store = MealWebStore(tmp_path)
    workflow = web_workflow(model, store, handler, clock=lambda: NOW)
    value = c_input.model_copy(deep=True)
    value.conditions["c_workflow"] = {"innovation": True}

    def read(meal):
        return PlanningContext(scope=meal.scope, data=c_context)

    def search(meal, query):
        return ScopedRead[RecipeSearchData](scope=meal.scope, data=c_found)

    planning = PlanningIntegration(
        model, read, workflow, search, web_store=store, clock=lambda: NOW
    )
    branch = planning(value, "meal", {})

    # 真实端口被调用两次；预算与回执沿任务/上下文账本持久化。
    assert calls == ["/search", "/extract"]
    ledger, receipt = store.load(
        value.request.task_id, c_context.context_id, value.scope.input_version
    )
    assert ledger["search_count"] == 1 and ledger["extract_count"] == 1
    assert receipt is not None and receipt["input_hash"]
    # 有扩展候选时转成对外提案；候选为空时给可执行兜底，不整轮失败。
    assert (
        branch.result.proposal is not None
        or branch.result.missing_fields == ["meal_generation"]
    )


if __name__ == "__main__" and sys.argv[1] == "--worker":
    # 直接执行本文件不会加载 pytest conftest，显式注入结构化模型替身。
    from fridge_agents.planning import conditions_model

    class WorkerConditionModel:
        def __call__(self, schema, instruction, data):
            request = conditions_model.ConditionExtractionInput.model_validate(data)
            text = "\n".join([*request.history, request.current])
            people = 2 if "两个人" in text or "2人" in text else None
            equipment = [item for item in ("炒锅", "汤锅", "电饭煲") if item in text]
            return schema(people=people, available_equipment=equipment)

    conditions_model.default_extractor = lambda: conditions_model.build_condition_extractor(
        WorkerConditionModel()
    )
    path, step = Path(sys.argv[2]), int(sys.argv[3])
    data = json.loads(path.read_text(encoding="utf-8"))
    events = []
    services = offline_services(
        ContextResult.model_validate(data["context"]),
        RecipeSearchData.model_validate(data["found"]),
        events,
    )
    engine = runtime(services, path.parent / "saved")
    value = MainInput.model_validate(data["input"])
    response = (
        engine.plan(value)
        if step == 0
        else engine.resume(value, data["replies"][step - 1])
    )
    print(
        json.dumps(
            {
                "response": response.model_dump(mode="json"),
                "events": events,
                "snapshot": engine.main.get_state(engine.config(value)).values[
                    "planning_state"
                ],
            },
            ensure_ascii=False,
        )
    )
