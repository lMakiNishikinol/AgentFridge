"""补问、持久恢复、复合请求和隔离。"""

from datetime import datetime

import pytest
from test_meal_orchestration import candidates as candidates
from test_meal_orchestration import context as context
from test_orchestration import assemble_tools as assemble_tools
from test_orchestration import identity as identity
from test_orchestration import night_request as night_request
from test_orchestration import planner_request as planner_request
from test_proposal_orchestration import proposal as proposal
from test_proposal_orchestration import review_services as review_services

from fridge_bridge.contracts import ErrorBody

from fridge_agents.orchestration.checkpoints import FileCheckpointSaver
from fridge_agents.orchestration.main import (
    MainInput,
    MainReply,
    MainServices,
    PlanningBranch,
    RouteDecision,
)
from fridge_agents.orchestration.meal import RunScope
from fridge_agents.orchestration.review import build_review_graph
from fridge_agents.orchestration.runtime import AgentRuntime
from fridge_agents.orchestration.tools import PlanningResult


def fake_router(value):
    if value.route == "auto":
        return RouteDecision(routes=["meal"])
    return RouteDecision(routes=["meal", "health"] if value.route == "composite" else [value.route])


def planner(meal=None, health=None):
    """Pack fake branch handlers into the main graph planning callback."""
    handlers = {"meal": meal, "health": health}

    def planning(value, route, snapshot):
        turns = {**snapshot.get("turns", {}), value.request.request_id: value.request.query}
        handler = handlers.get(route)
        if handler is None:
            result = PlanningResult(
                error=ErrorBody(code="CONTRACT_NOT_ENABLED", message="该分支未装配")
            )
        else:
            request = value.request.model_copy(update={"query": "\n".join(turns.values())})
            result = handler(request, value.context)
        return PlanningBranch(result=result, snapshot={**snapshot, "turns": turns})

    return planning


@pytest.fixture
def main_input(planner_request):
    return MainInput(
        request=planner_request,
        route="meal",
        scope=RunScope(household_id="house-1", task_id=planner_request.task_id, input_version=1),
    )


@pytest.fixture
def clock():
    return lambda: datetime.fromisoformat("2026-11-17T11:00:00+08:00")


def test_default_router_fails_closed_for_auto(assemble_tools, main_input, clock):
    assemble, _ = assemble_tools
    runtime = AgentRuntime(assemble(), MainServices(), clock=clock)
    with pytest.raises(ValueError, match="SUPERVISOR_REQUIRED"):
        runtime.plan(main_input.model_copy(update={"route": "auto"}))


def test_main_placeholders_and_night_are_explicit(assemble_tools, main_input, night_request, clock):
    assemble, _ = assemble_tools
    runtime = AgentRuntime(assemble(), clock=clock)
    assert runtime.plan(main_input).error.code == "CONTRACT_NOT_ENABLED"
    assert runtime.night(night_request).error.code == "CONTRACT_NOT_ENABLED"


def test_resume_across_new_runtime_instances_uses_current_waiting_round(
    assemble_tools, main_input, clock, tmp_path
):
    assemble, _ = assemble_tools
    calls = []

    def meal(request, context):
        calls.append(request.query)
        if "两个人" not in request.query:
            return PlanningResult(reply="几个人吃？", missing_fields=["servings"])
        return PlanningResult(reply="为两人准备菜谱。")

    location = tmp_path / "checkpoints"
    first = AgentRuntime(
        assemble(),
        MainServices(router=fake_router, planning=planner(meal=meal)),
        checkpointer=FileCheckpointSaver(location),
        clock=clock,
    )
    assert first.plan(main_input).state == "needs_input"
    assert first.plan(main_input).state == "needs_input"
    assert len(calls) == 1

    request = main_input.request.model_copy(
        update={
            "request_id": "reply-2",
            "invocation_id": "invocation-2",
            "query": "两个人",
            "reply_to_request_id": main_input.request.request_id,
        }
    )
    reply = MainReply(request=request, scope=main_input.scope.model_copy(update={"input_version": 2}))
    second = AgentRuntime(
        assemble(),
        MainServices(router=fake_router, planning=planner(meal=meal)),
        checkpointer=FileCheckpointSaver(location),
        clock=clock,
    )
    foreign = reply.model_copy(update={"scope": reply.scope.model_copy(update={"household_id": "other"})})
    with pytest.raises(ValueError):
        second.resume(main_input, foreign)
    response = second.resume(main_input, reply)
    assert response.state == "succeeded" and response.request_id == "reply-2"
    assert len(calls) == 2
    assert "试试主编排" in calls[1] and "两个人" in calls[1]
    assert second.resume(main_input, reply) == response
    assert len(calls) == 2


def test_same_task_changed_input_is_conflict(assemble_tools, main_input, clock):
    assemble, _ = assemble_tools
    runtime = AgentRuntime(assemble(), clock=clock)
    runtime.plan(main_input)
    changed = main_input.model_copy(
        update={"request": main_input.request.model_copy(update={"query": "替换内容"})}
    )
    with pytest.raises(ValueError, match="TASK_INPUT_CONFLICT"):
        runtime.plan(changed)


def test_all_round_receipts_replay_after_multiple_answers_and_restart(
    assemble_tools, main_input, clock, tmp_path
):
    assemble, _ = assemble_tools
    calls = []

    def meal(request, context):
        calls.append(request.request_id)
        if "两人" not in request.query:
            return PlanningResult(reply="几个人？", missing_fields=["servings"])
        if "清淡" not in request.query:
            return PlanningResult(reply="什么口味？", missing_fields=["taste"])
        return PlanningResult(reply="两人清淡菜谱")

    def runtime():
        return AgentRuntime(
            assemble(),
            MainServices(
                router=lambda _: RouteDecision(routes=["meal"]),
                planning=planner(meal=meal),
            ),
            checkpointer=FileCheckpointSaver(tmp_path),
            clock=clock,
        )

    first = runtime().plan(main_input)
    second_reply = MainReply(
        request=main_input.request.model_copy(
            update={
                "request_id": "reply-2",
                "invocation_id": "invocation-2",
                "query": "两人",
                "reply_to_request_id": main_input.request.request_id,
            }
        ),
        scope=main_input.scope.model_copy(update={"input_version": 2}),
        conditions={"servings": 2},
    )
    second = runtime().resume(main_input, second_reply)
    assert runtime().plan(main_input) == first
    assert runtime().resume(main_input, second_reply) == second
    third_reply = MainReply(
        request=second_reply.request.model_copy(
            update={
                "request_id": "reply-3",
                "invocation_id": "invocation-3",
                "query": "清淡",
                "reply_to_request_id": second_reply.request.request_id,
            }
        ),
        scope=main_input.scope.model_copy(update={"input_version": 3}),
        conditions={"taste": "清淡"},
    )
    reused_invocation = third_reply.model_copy(
        update={
            "request": third_reply.request.model_copy(
                update={"invocation_id": main_input.request.invocation_id}
            )
        }
    )
    with pytest.raises(ValueError, match="TASK_INPUT_CONFLICT"):
        runtime().resume(main_input, reused_invocation)
    third = runtime().resume(main_input, third_reply)
    assert (first.state, second.state, third.state) == ("needs_input", "needs_input", "succeeded")
    restored = runtime()
    assert restored.plan(main_input) == first
    assert restored.resume(main_input, second_reply) == second
    assert restored.resume(main_input, third_reply) == third
    changed = main_input.model_copy(update={"conditions": {"servings": 9}})
    with pytest.raises(ValueError, match="TASK_INPUT_CONFLICT"):
        restored.plan(changed)
    for reply in (second_reply, third_reply):
        with pytest.raises(ValueError, match="TASK_INPUT_CONFLICT"):
            restored.resume(main_input, reply.model_copy(update={"conditions": {"servings": 9}}))
        altered_request = reply.request.model_copy(update={"query": "同键换内容"})
        with pytest.raises(ValueError, match="TASK_INPUT_CONFLICT"):
            restored.resume(main_input, reply.model_copy(update={"request": altered_request}))
    assert calls == [main_input.request.request_id, "reply-2", "reply-3"]


def test_resume_rejects_changed_original_anchor(assemble_tools, main_input, clock):
    assemble, _ = assemble_tools
    runtime = AgentRuntime(
        assemble(),
        MainServices(router=fake_router, planning=planner(
            meal=lambda request, context: PlanningResult(
                reply="几个人？", missing_fields=["servings"]
            )
        )),
        clock=clock,
    )
    runtime.plan(main_input)
    altered = main_input.model_copy(update={"conditions": {"foreign": True}})
    reply = MainReply(
        request=main_input.request.model_copy(
            update={
                "request_id": "reply-2",
                "invocation_id": "invocation-2",
                "query": "两人",
                "reply_to_request_id": main_input.request.request_id,
            }
        ),
        scope=main_input.scope.model_copy(update={"input_version": 2}),
    )
    with pytest.raises(ValueError, match="TASK_INPUT_CONFLICT"):
        runtime.resume(altered, reply)


def test_legacy_checkpoints_replay_recorded_rounds_after_upgrade(
    assemble_tools, main_input, clock, tmp_path, monkeypatch
):
    from fridge_agents.orchestration import main

    assemble, _ = assemble_tools
    calls = []

    def meal(request, context):
        calls.append(request.request_id)
        if "两人" not in request.query:
            return PlanningResult(reply="几个人？", missing_fields=["servings"])
        if "清淡" not in request.query:
            return PlanningResult(reply="什么口味？", missing_fields=["taste"])
        return PlanningResult(reply="两人菜谱")

    def runtime():
        return AgentRuntime(
            assemble(),
            MainServices(
                router=lambda _: RouteDecision(routes=["meal"]),
                planning=planner(meal=meal),
            ),
            checkpointer=FileCheckpointSaver(tmp_path),
            clock=clock,
        )

    reply = MainReply(
        request=main_input.request.model_copy(
            update={
                "request_id": "reply-2",
                "invocation_id": "invocation-2",
                "query": "两人",
                "reply_to_request_id": main_input.request.request_id,
            }
        ),
        scope=main_input.scope.model_copy(update={"input_version": 2}),
    )
    # 模拟旧版节点仅保存当前响应，没有逐轮回执。
    with monkeypatch.context() as patch:
        patch.setattr(main, "_record_response", lambda state, response: {"response": response})
        first = runtime().plan(main_input)
        second = runtime().resume(main_input, reply)
    upgraded = runtime()
    assert upgraded.plan(main_input) == first
    assert upgraded.resume(main_input, reply) == second
    third = MainReply(
        request=reply.request.model_copy(
            update={
                "request_id": "reply-3",
                "invocation_id": "invocation-3",
                "query": "清淡",
                "reply_to_request_id": reply.request.request_id,
            }
        ),
        scope=main_input.scope.model_copy(update={"input_version": 3}),
    )
    reused = third.model_copy(
        update={
            "request": third.request.model_copy(
                update={
                    "invocation_id": main_input.request.invocation_id,
                }
            )
        }
    )
    with pytest.raises(ValueError, match="TASK_INPUT_CONFLICT"):
        upgraded.resume(main_input, reused)
    response = upgraded.resume(main_input, third)
    assert response.state == "succeeded"
    assert runtime().resume(main_input, third) == response
    assert runtime().plan(main_input) == first
    assert calls == [main_input.request.request_id, reply.request.request_id, third.request.request_id]


def test_composite_routes_run_meal_then_health(assemble_tools, main_input, clock):
    assemble, _ = assemble_tools
    calls = []

    def meal(request, context):
        calls.append("meal")
        return PlanningResult(reply="本顿按要求安排。")

    def health(request, context):
        calls.append("health")
        return PlanningResult(reply="长期设置另行确认。")

    request = main_input.request.model_copy(update={"query": "今晚晚饭清淡一点，以后也记住"})
    runtime = AgentRuntime(
        assemble(),
        MainServices(
            router=lambda _: RouteDecision(routes=["meal", "health"]),
            planning=planner(meal=meal, health=health),
        ),
        clock=clock,
    )
    result = runtime.plan(main_input.model_copy(update={"request": request, "route": "auto"}))
    assert calls == ["meal", "health"]
    assert "本顿" in result.reply and "长期" in result.reply


def test_query_can_be_clarified_into_meal_route(assemble_tools, main_input, clock):
    assemble, _ = assemble_tools
    value = main_input.model_copy(update={"route": "auto"})
    decisions = iter(("query", "meal"))
    runtime = AgentRuntime(
        assemble(),
        MainServices(
            router=lambda _: RouteDecision(routes=[next(decisions)]),
            planning=planner(
                meal=lambda request, context: PlanningResult(reply="菜谱分支")
            ),
        ),
        clock=clock,
    )
    assert runtime.plan(value).state == "needs_input"
    request = value.request.model_copy(
        update={
            "request_id": "r2",
            "invocation_id": "i2",
            "query": "晚饭吃什么",
            "reply_to_request_id": value.request.request_id,
        }
    )
    response = runtime.resume(
        value, MainReply(request=request, scope=value.scope.model_copy(update={"input_version": 2}))
    )
    assert response.reply == "菜谱分支"


def test_main_meal_workflow_can_attach_independent_review(
    assemble_tools,
    main_input,
    clock,
    proposal,
    review_services,
):
    assemble, _ = assemble_tools

    def planning(value, route, snapshot):
        return PlanningBranch(
            result=PlanningResult(proposal=proposal),
            snapshot={**snapshot, "meal": {"conventional": None}},
        )

    runtime = AgentRuntime(
        assemble(),
        MainServices(
            planning=planning,
            proposal_graph=build_review_graph(review_services).compile(),
        ),
        clock=clock,
    )
    response = runtime.plan(main_input)
    assert response.state == "succeeded" and response.stage == "reviewed"
    assert response.review_status == "passed" and response.result_ref == "draft-1"
    snapshot = runtime.main.get_state(runtime.config(main_input))
    assert snapshot.values["proposal_results"]["meal"]["outcome"].confirmable_option_ids == ["good"]


def test_concurrent_duplicate_runtime_calls_only_advance_once(assemble_tools, main_input, clock):
    from concurrent.futures import ThreadPoolExecutor

    assemble, _ = assemble_tools
    calls = []

    def meal(request, context):
        calls.append(request.request_id)
        return PlanningResult(reply="已生成回复")

    runtime = AgentRuntime(
        assemble(),
        MainServices(router=fake_router, planning=planner(meal=meal)),
        clock=clock,
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: runtime.plan(main_input), range(2)))
    assert responses[0] == responses[1]
    assert calls == [main_input.request.request_id]


def test_resumed_conditions_cannot_change_on_replay(assemble_tools, main_input, clock):
    assemble, _ = assemble_tools
    runtime = AgentRuntime(
        assemble(),
        MainServices(router=fake_router, planning=planner(
            meal=lambda request, context: (
                PlanningResult(reply="已处理")
                if "两人" in request.query
                else PlanningResult(reply="几个人？", missing_fields=["servings"])
            )
        )),
        clock=clock,
    )
    runtime.plan(main_input)
    request = main_input.request.model_copy(
        update={
            "request_id": "r2",
            "invocation_id": "i2",
            "query": "两人",
            "reply_to_request_id": main_input.request.request_id,
        }
    )
    reply = MainReply(
        request=request,
        scope=main_input.scope.model_copy(update={"input_version": 2}),
        conditions={"servings": 2},
    )
    assert runtime.resume(main_input, reply).state == "succeeded"
    with pytest.raises(ValueError, match="TASK_INPUT_CONFLICT"):
        runtime.resume(main_input, reply.model_copy(update={"conditions": {"servings": 3}}))


def test_composite_reply_replans_earlier_branch_at_new_input_version(assemble_tools, main_input, clock):
    assemble, _ = assemble_tools
    calls = []

    def meal(request, context):
        calls.append(request.query)
        return PlanningResult(reply="新条件菜谱" if "不吃鸡蛋" in request.query else "旧条件菜谱")

    def health(request, context):
        if "不吃鸡蛋" not in request.query:
            return PlanningResult(reply="还有什么限制？", missing_fields=["restrictions"])
        return PlanningResult(reply="长期限制需单独确认")

    value = main_input.model_copy(update={"route": "composite"})
    runtime = AgentRuntime(
        assemble(),
        MainServices(router=fake_router, planning=planner(meal=meal, health=health)),
        clock=clock,
    )
    assert runtime.plan(value).state == "needs_input"
    request = value.request.model_copy(
        update={
            "request_id": "r2",
            "invocation_id": "i2",
            "query": "不吃鸡蛋",
            "reply_to_request_id": value.request.request_id,
        }
    )
    response = runtime.resume(
        value,
        MainReply(
            request=request,
            scope=value.scope.model_copy(update={"input_version": 2}),
            conditions={"restrictions": ["egg"]},
        ),
    )
    assert len(calls) == 2
    assert "新条件菜谱" in response.reply and "旧条件菜谱" not in response.reply


def test_expired_incomplete_checkpoint_does_not_execute_new_nodes(assemble_tools, main_input, clock):
    from fridge_agents.orchestration.main import build_main_graph

    assemble, _ = assemble_tools
    runtime = AgentRuntime(assemble(), clock=clock)
    graph = build_main_graph().compile(
        checkpointer=runtime.checkpointer, interrupt_before=["run_branch"]
    )
    graph.invoke({"input": main_input}, runtime.config(main_input))
    runtime.clock = lambda: main_input.request.execution_not_after
    with pytest.raises(ValueError, match="EXECUTION_EXPIRED"):
        runtime.plan(main_input)


def test_reply_to_finished_round_keeps_previous_route(assemble_tools, main_input, clock):
    """补答落到已结束回合时沿用上一轮单分支路由，不退回 auto 重新判意图。"""
    assemble, _ = assemble_tools
    calls = []

    def meal(request, context):
        calls.append(request.query)
        return PlanningResult(reply="已处理")

    runtime = AgentRuntime(
        assemble(),
        MainServices(router=fake_router, planning=planner(meal=meal)),
        clock=clock,
    )
    assert runtime.plan(main_input).state == "succeeded"
    request = main_input.request.model_copy(
        update={
            "request_id": "reply-after-finish",
            "invocation_id": "invocation-after-finish",
            "query": "两人",
            "reply_to_request_id": main_input.request.request_id,
        }
    )
    value = MainInput(
        request=request,
        route="auto",
        scope=main_input.scope.model_copy(update={"input_version": 2}),
    )
    assert runtime.plan(value).state == "succeeded"
    assert calls == [main_input.request.query, "两人"]
