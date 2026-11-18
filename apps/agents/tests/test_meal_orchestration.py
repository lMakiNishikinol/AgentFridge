"""④互斥路径、真实重叠和作用域汇合。"""

from dataclasses import replace
from threading import Barrier, Event

import pytest
from fridge_bridge.business import ContextResult
from fridge_bridge.contracts import ErrorBody
from test_orchestration import identity as identity
from test_orchestration import planner_request as planner_request

from fridge_agents.orchestration.checkpoints import FileCheckpointSaver
from fridge_agents.orchestration.meal import (
    MealInput,
    MealServices,
    RecipeSearchData,
    RetrievalPlan,
    RunScope,
    ScopedRead,
    build_meal_graph,
)
from fridge_agents.orchestration.tools import PlanningResult


@pytest.fixture
def meal_input(planner_request):
    return MealInput(
        request=planner_request,
        scope=RunScope(household_id="house-1", task_id=planner_request.task_id, input_version=1),
        retrieval=RetrievalPlan(mode="parallel", query="两人家常菜"),
    )


@pytest.fixture
def context():
    return ContextResult.model_validate(
        {
            "context_id": "context-1",
            "versions": {"inventory_version": 3, "profile_version": 2},
            "inventory": [],
            "profile": {"explicit": None, "inferred": []},
            "candidates": [],
            "evidence": [],
            "missing_fields": [],
        }
    )


@pytest.fixture
def candidates():
    return RecipeSearchData(
        items=[
            {
                "recipe_id": "recipe-1",
                "recipe": {"title": "番茄炒蛋"},
                "source": {"title": "固定样例"},
                "score": 0.9,
            }
        ],
        embedding_model="fixture",
        embedding_profile="fixture-v1",
    )


@pytest.fixture
def services(context, candidates):
    return MealServices(
        read_context=lambda value: ScopedRead[ContextResult](scope=value.scope, data=context),
        search=lambda value, query: ScopedRead[RecipeSearchData](scope=value.scope, data=candidates),
        build_query=lambda value, current: f"本轮库存版本{current.versions.inventory_version}",
        meal_handler=lambda value, current, found: PlanningResult(reply=found.items[0].recipe["title"]),
    )


@pytest.mark.parametrize("first", ["context", "search"])
def test_parallel_reads_overlap_and_join_once(meal_input, context, candidates, services, first):
    started = Barrier(2)
    first_done = Event()
    calls = []

    def read(tag, data, value):
        started.wait(timeout=5)
        if tag != first:
            assert first_done.wait(timeout=5)
        calls.append(tag)
        if tag == first:
            first_done.set()
        return ScopedRead(scope=value.scope, data=data)

    def plan(value, current, found):
        assert len(calls) == 2
        calls.append("plan")
        return PlanningResult(reply="可行方案")

    bound = replace(
        services,
        read_context=lambda value: read("context", context, value),
        search=lambda value, query: read("search", candidates, value),
        meal_handler=plan,
    )
    result = build_meal_graph(bound).compile().invoke({"input": meal_input})
    assert calls == [first, "search" if first == "context" else "context", "plan"]
    assert result["result"].reply == "可行方案"


def test_dependent_query_uses_this_round_context(meal_input, services, context, candidates):
    calls = []

    def read(value):
        calls.append("context")
        return ScopedRead[ContextResult](scope=value.scope, data=context)

    def search(value, query):
        calls.append(query)
        assert query == "本轮库存版本3"
        return ScopedRead[RecipeSearchData](scope=value.scope, data=candidates)

    value = meal_input.model_copy(update={"retrieval": RetrievalPlan(mode="dependent")})
    result = (
        build_meal_graph(replace(services, read_context=read, search=search))
        .compile()
        .invoke({"input": value})
    )
    assert calls == ["context", "本轮库存版本3"]
    assert result["result"].reply == "番茄炒蛋"


def test_joined_reads_survive_a_fresh_python_process(meal_input, services, tmp_path):
    import subprocess
    import sys

    config = {"configurable": {"thread_id": "process-recovery"}}
    build_meal_graph(services).compile(
        checkpointer=FileCheckpointSaver(tmp_path), interrupt_before=["plan"]
    ).invoke({"input": meal_input}, config)
    script = """
import sys
from pathlib import Path
from fridge_agents.orchestration.checkpoints import FileCheckpointSaver
from fridge_agents.orchestration.meal import MealServices, build_meal_graph
from fridge_agents.orchestration.tools import PlanningResult
def unexpected(*args):
    raise AssertionError('completed reads were called again')
services = MealServices(unexpected, unexpected, unexpected,
    lambda value, context, found: PlanningResult(reply=found.items[0].recipe['title']))
graph = build_meal_graph(services).compile(checkpointer=FileCheckpointSaver(Path(sys.argv[1])))
result = graph.invoke(None, {'configurable': {'thread_id': 'process-recovery'}})
assert result['result'].reply and result['result'].error is None
print('fresh-process-recovery-ok')
"""
    result = subprocess.run(
        [sys.executable, "-B", "-c", script, str(tmp_path)], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stderr
    assert "fresh-process-recovery-ok" in result.stdout


def test_failed_dependent_context_skips_search(meal_input, services):
    def fail(value):
        return ScopedRead[ContextResult](
            scope=value.scope, error=ErrorBody(code="UNAVAILABLE", message="暂不可用")
        )

    def unexpected(*args):
        pytest.fail("依赖上下文失败后执行了检索")

    value = meal_input.model_copy(update={"retrieval": RetrievalPlan(mode="dependent")})
    graph = build_meal_graph(replace(services, read_context=fail, search=unexpected)).compile()
    assert graph.invoke({"input": value})["result"].error.code == "UNAVAILABLE"


@pytest.mark.parametrize("changes", [{"household_id": "other"}, {"task_id": "other"}, {"input_version": 0}])
def test_scoped_join_rejects_old_or_foreign_results(meal_input, services, candidates, changes):
    def stale(value, query):
        return ScopedRead[RecipeSearchData](scope=value.scope.model_copy(update=changes), data=candidates)

    graph = build_meal_graph(replace(services, search=stale)).compile()
    result = graph.invoke({"input": meal_input})["result"]
    assert result.error.code == "READ_SCOPE_MISMATCH"
    assert result.proposal is None


def test_empty_candidates_is_no_match_not_service_failure(meal_input, services, candidates):
    empty = candidates.model_copy(update={"items": []})
    graph = build_meal_graph(
        replace(services, search=lambda value, query: ScopedRead(scope=value.scope, data=empty))
    ).compile()
    result = graph.invoke({"input": meal_input})["result"]
    assert result.error is None and result.proposal is None
    assert "没有匹配" in result.reply


def test_missing_required_condition_asks_before_reading(meal_input, services):
    def unexpected(*args):
        pytest.fail("已有明确补问时执行了外部读取")

    value = meal_input.model_copy(
        update={
            "retrieval": RetrievalPlan(
                mode="parallel",
                question="几个人吃？",
                missing_fields=["servings"],
            )
        }
    )
    graph = build_meal_graph(replace(services, read_context=unexpected, search=unexpected)).compile()
    result = graph.invoke({"input": value})["result"]
    assert result.missing_fields == ["servings"]


def test_optional_history_missing_does_not_block_planning(meal_input, services, context):
    context = context.model_copy(update={"missing_fields": ["optional_history"]})
    graph = build_meal_graph(
        replace(services, read_context=lambda value: ScopedRead(scope=value.scope, data=context))
    ).compile()
    assert graph.invoke({"input": meal_input})["result"].reply == "番茄炒蛋"


def test_dependent_missing_condition_asks_before_query(meal_input, services):
    def unexpected(*args):
        pytest.fail("必要条件尚未补齐时构造了查询")

    value = meal_input.model_copy(update={"retrieval": RetrievalPlan(mode="dependent")})
    bound = replace(
        services,
        build_query=unexpected,
        search=unexpected,
        check_requirements=lambda *args: PlanningResult(reply="有蒸锅吗？", missing_fields=["equipment"]),
    )
    result = build_meal_graph(bound).compile().invoke({"input": value})["result"]
    assert result.missing_fields == ["equipment"]


def test_rebuilt_graph_resumes_joined_reads_without_fetching_again(meal_input, services, tmp_path):
    config = {"configurable": {"thread_id": "meal-recovery"}}
    location = tmp_path / "saver"
    first = build_meal_graph(services).compile(
        checkpointer=FileCheckpointSaver(location), interrupt_before=["plan"]
    )
    first.invoke({"input": meal_input}, config)
    assert first.get_state(config).next == ("plan",)

    def unexpected(*args):
        pytest.fail("恢复已汇合的读取时重复请求了外部数据")

    second = build_meal_graph(replace(services, read_context=unexpected, search=unexpected)).compile(
        checkpointer=FileCheckpointSaver(location)
    )
    result = second.invoke(None, config)
    assert result["result"].reply == "番茄炒蛋"
