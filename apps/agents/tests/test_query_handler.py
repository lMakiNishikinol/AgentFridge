"""普通查询处理器：复用 T01 上下文与 DeepSeek，返回纯文本回复。"""

import pytest
from fridge_bridge.business import ContextResult
from fridge_bridge.contracts import ErrorBody
from test_main_runtime import clock as clock
from test_meal_orchestration import context as context
from test_orchestration import assemble_tools as assemble_tools
from test_orchestration import identity as identity
from test_orchestration import planner_request as planner_request

from fridge_agents.deploy.query import build_query_handler
from fridge_agents.orchestration.main import MainInput, MainServices, RouteDecision
from fridge_agents.orchestration.meal import RetrievalPlan, RunScope, ScopedRead
from fridge_agents.orchestration.runtime import AgentRuntime


@pytest.fixture
def query_input(planner_request):
    """普通问句：不命中 ④/③ 关键词，规则路由落在 query。"""
    return MainInput(
        request=planner_request.model_copy(update={"query": "冰箱里还有什么"}),
        route="auto",
        scope=RunScope(household_id="house-1", task_id=planner_request.task_id, input_version=1),
    )


def test_query_route_answers_with_model_text_instead_of_intent_question(
    assemble_tools, query_input, context, clock
):
    assemble, _ = assemble_tools
    # 未装配处理器时是固定澄清句，这正是要替换掉的旧行为。
    blocked = AgentRuntime(
        assemble(),
        MainServices(router=lambda _: RouteDecision(routes=["query"])),
        clock=clock,
    ).plan(query_input)
    assert blocked.state == "needs_input"
    assert blocked.missing_fields == ["intent"]

    prompts: list[str] = []

    def read(value):
        raise AssertionError("本轮已带上下文，不应再读 T01")

    def chat(prompt: str) -> str:
        prompts.append(prompt)
        return "冰箱里还有 2 个番茄，其余暂无数据。"

    handler = build_query_handler(read, chat=chat)
    runtime = AgentRuntime(assemble(), MainServices(router=lambda _: RouteDecision(routes=["query"]), query_handler=handler), clock=clock)
    response = runtime.plan(query_input.model_copy(update={"context": context}))

    assert response.state == "succeeded"
    assert response.missing_fields == []
    assert response.reply == "冰箱里还有 2 个番茄，其余暂无数据。"
    assert "冰箱里还有什么" in prompts[0]
    assert "库存" in prompts[0] and "画像" in prompts[0]


def test_missing_context_reads_t01_and_surfaces_its_error(assemble_tools, query_input, clock):
    assemble, _ = assemble_tools
    calls = []

    def read(value):
        calls.append(value)
        return ScopedRead[ContextResult](
            scope=value.scope, error=ErrorBody(code="CONTEXT_UNAVAILABLE", message="上下文读取失败")
        )

    handler = build_query_handler(read, chat=lambda prompt: pytest.fail("读取失败不应调用模型"))
    response = AgentRuntime(
        assemble(), MainServices(router=lambda _: RouteDecision(routes=["query"]), query_handler=handler), clock=clock
    ).plan(query_input)

    assert response.state == "failed"
    assert response.error.code == "CONTEXT_UNAVAILABLE"
    assert calls[0].retrieval == RetrievalPlan(mode="dependent")
    assert calls[0].user_turns == []


def test_missing_context_uses_the_t01_read_for_the_answer(assemble_tools, query_input, context, clock):
    assemble, _ = assemble_tools
    prompts: list[str] = []

    def read(value):
        return ScopedRead[ContextResult](scope=value.scope, data=context)

    def chat(prompt: str) -> str:
        prompts.append(prompt)
        return "目前没有库存记录。"

    handler = build_query_handler(read, chat=chat)
    response = AgentRuntime(
        assemble(), MainServices(router=lambda _: RouteDecision(routes=["query"]), query_handler=handler), clock=clock
    ).plan(query_input)

    assert response.state == "succeeded"
    assert response.reply == "目前没有库存记录。"
    assert "冰箱里还有什么" in prompts[0]
