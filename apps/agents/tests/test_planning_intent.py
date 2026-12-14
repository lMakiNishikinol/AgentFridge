"""路由回调协议及人工标注样例；不把固定响应计为真实NLU准确率。"""

import json
from pathlib import Path

import pytest
from fridge_agents.orchestration.main import MainInput
from fridge_agents.planning.intent import PlanningIntent, PlanningIntentRouter
from test_c_planning import NOW

pytest_plugins = ["test_c_planning"]
CASES = json.loads(
    (
        Path(__file__).parents[1]
        / "src/fridge_agents/planning/intent_cases.fixture.json"
    ).read_text(encoding="utf-8")
)["cases"]


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_annotated_route_callback_contract(c_input, case):
    calls = []

    def model(schema, instruction, data):
        assert schema is PlanningIntent
        calls.append(data)
        return PlanningIntent(
            intent=case["intent"], quote=case["text"], question=case.get("question")
        )

    value = MainInput(
        request=c_input.request.model_copy(update={"query": case["text"]}),
        scope=c_input.scope,
    )
    assert (
        PlanningIntentRouter(model, clock=lambda: NOW)(value).routes == case["routes"]
    )
    assert calls == [{"query": case["text"]}]


def test_intent_does_not_accept_quote_from_elsewhere(c_input):
    value = MainInput(request=c_input.request, scope=c_input.scope)
    router = PlanningIntentRouter(
        lambda *args: PlanningIntent(intent="consult", quote="编造的引用"),
        clock=lambda: NOW,
    )
    with pytest.raises(ValueError, match="QUOTE_INVALID"):
        router(value)


@pytest.mark.parametrize(
    ("query", "intent", "routes"),
    [
        ("别记住‘过敏’，我只是问晚饭吃什么", "meal", ["meal"]),
        ("有人说‘库存里的食材能不能吃’，我这里只做健康咨询", "consult", ["health"]),
        ("库存里的苹果怎么保存", "clarify", ["health"]),
    ],
)
def test_model_intent_is_not_overridden_by_words_in_user_text(c_input, query, intent, routes):
    value = MainInput(request=c_input.request.model_copy(update={"query": query}), scope=c_input.scope)
    router = PlanningIntentRouter(
        lambda schema, _, data: schema(intent=intent, quote=data["query"], question="请确认意图"),
        clock=lambda: NOW,
    )
    assert router(value).routes == routes


def test_explicit_route_and_expiry_do_not_call_model(c_input):
    router = PlanningIntentRouter(
        lambda *args: pytest.fail("unexpected model"), clock=lambda: NOW
    )
    value = MainInput(request=c_input.request, scope=c_input.scope, route="composite")
    assert router(value).routes == ["health", "meal"]
    value.request.execution_not_after = NOW
    with pytest.raises(ValueError, match="EXECUTION_EXPIRED"):
        router(value)

