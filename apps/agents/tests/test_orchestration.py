"""通过主图调用 B 的真实子图，以及验证占位工具的接入边界。"""

import hashlib
import json
from datetime import UTC, datetime
from dataclasses import replace
from decimal import Decimal

import pytest
from fridge_bridge.business import ProposalCreate
from fridge_bridge.runtime import NightRequest, PlannerRequest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END
from langchain.tools import tool
from langchain_core.runnables import RunnableLambda
from langgraph.types import Command, interrupt
from PIL import Image

from fridge_agents.analysis.graph import build_analysis_agent
from fridge_agents.analysis.tools import build_catalog_tools
from fridge_agents.analysis.schemas import AnalysisInput, AnalysisResult
from fridge_agents.orchestration.graph import build_chat_graph, build_device_graph, build_night_graph
from fridge_agents.orchestration.tools import NightResult, PlanningResult, build_orchestration_tools
from fridge_agents.vision.graph import build_vision_agent
from fridge_agents.vision.providers import ProviderReply


@pytest.fixture
def assemble_tools(workspace, fixture_catalog):
    class OfflineProvider:
        mode = "test"
        food = {"food_name": "茄子", "category": "蔬菜", "count": 1, "status": "identified",
                "alternatives": [], "reason": "联调样例"}
        calls = 0
        foods = None

        def describe(self, image, prompt):
            self.calls += 1
            assert image.exists()
            assert "食品识别" in prompt.to_string()
            return ProviderReply(
                json.dumps({"foods": self.foods if self.foods is not None else [self.food]}, ensure_ascii=False),
                "test-model", "provider-1", datetime.now(UTC),
            )

    provider = OfflineProvider()
    vision_agent = build_vision_agent(provider, workspace)
    analysis_agent = build_analysis_agent(build_catalog_tools(fixture_catalog))

    def assemble(**handlers):
        return build_orchestration_tools(vision_agent, analysis_agent, **handlers)

    return assemble, provider


@pytest.fixture
def device_input(workspace, analysis_input):
    image = workspace.root / "food.png"
    Image.new("RGB", (12, 12), "purple").save(image)
    return {"input": {
        "vision": {
            "request": {
                "request_id": "vision-1", "task_id": "task-1", "event_id": "event-1",
                "observed_event_version": 1, "inference_run_id": "run-1",
                "images": [{"frame_id": "frame-1", "media_ref": "media-1",
                            "sha256": hashlib.sha256(image.read_bytes()).hexdigest()}],
            },
            "local_images": {"media-1": image},
        },
        "analysis_conditions": {
            k: v for k, v in analysis_input.items() if k not in {"food_name", "request_id"}
        },
    }}


@pytest.fixture
def identity():
    return {
        "request_id": "request-1", "task_id": "task-1", "invocation_id": "invocation-1",
        "context_id": "context-1", "checkpoint_id": "checkpoint-1",
        "execution_not_after": "2026-11-17T12:00:00+08:00",
        "reply_deadline_at": "2026-11-17T12:01:00+08:00",
    }


@pytest.fixture
def planner_request(identity):
    return PlannerRequest(
        **identity, agent="main", route_id="0123abcd", thread_id="thread-1", query="试试主编排",
    )


@pytest.fixture
def night_request(identity):
    return NightRequest(**identity, batch_id="batch-1", expected_profile_version=2, evidence_refs=["event-1"])


def test_device_calls_b_subgraphs_in_order(assemble_tools, device_input):
    assemble, provider = assemble_tools
    tools = assemble()
    assert [tool.name for tool in (tools.recognize, tools.analyze, tools.health, tools.meal, tools.night)] == [
        "recognize", "analyze", "health", "meal", "night",
    ]

    result = build_device_graph(tools).compile().invoke(device_input)

    observation = result["vision_result"].response
    assert observation.items[0].name == "茄子"
    assert observation.items[0].evidence_frame_ids == ["frame-1"]
    assert provider.calls == 1
    analysis = result["analysis_result"]
    assert analysis.request_id == "vision-1"
    assert analysis.food_name == "茄子"
    assert analysis.nutrition_for_weight.energy_kcal == Decimal("250.00")
    assert analysis.status == "needs_input"
    assert result["outcome"].state == "waiting_user"
    assert "nutrition.fiber_g" in result["outcome"].missing_fields


def test_device_skips_analysis_on_uncertain_recognition(assemble_tools, device_input):
    assemble, provider = assemble_tools
    provider.food = {**provider.food, "food_name": "不确定", "category": "不确定", "status": "uncertain"}
    # 非法食品分析字段可检验分析节点未运行。
    device_input["input"]["analysis_conditions"] = {"weight_g": "-1"}

    result = build_device_graph(assemble()).compile().invoke(device_input)

    assert result["vision_result"].response.state == "needs_input"
    assert result["analysis_result"] is None
    assert result["outcome"].state == "waiting_user"
    assert "food_identity" in result["outcome"].missing_fields
    assert provider.calls == 1


def test_named_food_with_missing_count_still_runs_analysis(assemble_tools, device_input):
    assemble, provider = assemble_tools
    provider.food = {**provider.food, "count": None}

    result = build_device_graph(assemble()).compile().invoke(device_input)

    assert result["vision_result"].response.missing_fields == ["quantity"]
    assert result["analysis_result"].nutrition_for_weight.energy_kcal == Decimal("250.00")
    assert result["outcome"].state == "waiting_user"
    assert "quantity" in result["outcome"].missing_fields
    assert provider.calls == 1


def test_complete_observation_and_analysis_finish_successfully(assemble_tools, device_input, fixture_catalog):
    assemble, _ = assemble_tools
    fixture_catalog.nutrition[0].nutrients.fiber_g = Decimal("1")
    fixture_catalog.nutrition[0].nutrients.sodium_mg = Decimal("2")

    result = build_device_graph(assemble()).compile().invoke(device_input)

    assert result["analysis_result"].status == "ready"
    assert result["outcome"].state == "succeeded"
    assert result["outcome"].missing_fields == []
    assert result["outcome"].error is None


def test_rejected_image_preserves_failure_and_skips_analysis(assemble_tools, device_input):
    assemble, provider = assemble_tools
    device_input["input"]["vision"]["request"]["images"][0]["sha256"] = "0" * 64

    result = build_device_graph(assemble()).compile().invoke(device_input)

    assert result["vision_result"].error.code == "IMAGE_HASH_MISMATCH"
    assert result["analysis_result"] is None
    assert result["outcome"].state == "failed"
    assert result["outcome"].error.code == "IMAGE_HASH_MISMATCH"
    assert provider.calls == 0


def test_missing_analysis_conditions_stay_unknown(assemble_tools, device_input):
    assemble, _ = assemble_tools
    device_input["input"]["analysis_conditions"] = {}

    result = build_device_graph(assemble()).compile().invoke(device_input)

    assert result["analysis_result"].status == "needs_input"
    assert result["analysis_result"].nutrition_for_weight is None
    assert {"weight_g", "food_state", "storage"} <= set(result["outcome"].missing_fields)
    assert result["outcome"].state == "waiting_user"


@pytest.mark.parametrize("multiple", [True, False])
def test_non_unique_or_absent_target_requires_annotation(assemble_tools, device_input, multiple):
    assemble, provider = assemble_tools
    provider.foods = [provider.food, {**provider.food, "food_name": "番茄"}] if multiple else []
    device_input["input"]["analysis_conditions"] = {"weight_g": "-1"}

    result = build_device_graph(assemble()).compile().invoke(device_input)

    assert result["vision_result"].response.event_id == "event-1"
    assert len(result["vision_result"].response.items) == (2 if multiple else 0)
    assert result["analysis_result"] is None
    assert result["outcome"].state == "waiting_user"
    assert "food_identity" in result["outcome"].missing_fields
    assert provider.calls == 1


def test_unconfirmed_prepared_dish_still_waits_for_confirmation(assemble_tools, device_input):
    assemble, provider = assemble_tools
    provider.food = {**provider.food, "food_name": "番茄炒蛋", "category": "熟菜",
                     "food_form": "prepared_dish", "count": None}

    result = build_device_graph(assemble()).compile().invoke(device_input)

    assert result["analysis_result"] is None
    assert result["outcome"].state == "waiting_user"
    assert "leftover_confirmation" in result["outcome"].missing_fields


def test_confirmed_leftover_uses_b_leftover_analysis(assemble_tools, device_input):
    assemble, provider = assemble_tools
    provider.food = {**provider.food, "food_name": "番茄炒蛋", "category": "熟菜",
                     "food_form": "prepared_dish", "count": None}
    device_input["input"]["vision"]["confirmed_leftover"] = True
    device_input["input"]["analysis_conditions"]["food_state"] = "cooked"

    result = build_device_graph(assemble()).compile().invoke(device_input)

    assert result["vision_result"].response.items[0].category == "leftover"
    assert result["analysis_result"].leftover_advice is not None
    assert result["analysis_result"].leftover_advice.decision == "needs_input"
    assert "leftover_confirmation" not in result["outcome"].missing_fields
    assert result["outcome"].state == "waiting_user"
    assert provider.calls == 1


def test_invalid_analysis_input_keeps_correlated_recognition(assemble_tools, device_input):
    assemble, provider = assemble_tools
    device_input["input"]["analysis_conditions"]["weight_g"] = "-1"

    result = build_device_graph(assemble()).compile().invoke(device_input)

    assert result["vision_result"].response.event_id == "event-1"
    assert result["vision_result"].response.items[0].evidence_frame_ids == ["frame-1"]
    assert result["analysis_result"] is None
    assert result["outcome"].state == "failed"
    assert result["outcome"].error.code == "INVALID_ANALYSIS_INPUT"
    assert provider.calls == 1


def test_analysis_exception_keeps_observation_and_hides_exception_text(assemble_tools, device_input):
    assemble, provider = assemble_tools

    @tool
    def broken(request: AnalysisInput) -> dict:
        """模拟分析调用异常。"""
        raise RuntimeError("private-provider-details")

    tools = replace(assemble(), analyze=broken)
    result = build_device_graph(tools).compile().invoke(device_input)

    assert result["vision_result"].response.event_id == "event-1"
    assert result["outcome"].state == "failed"
    assert result["outcome"].error.code == "ANALYSIS_CALL_FAILED"
    assert "private-provider-details" not in result["outcome"].model_dump_json()
    assert provider.calls == 1


def test_analysis_returned_failure_keeps_both_results(assemble_tools, device_input):
    assemble, _ = assemble_tools

    @tool
    def failed(request: AnalysisInput) -> AnalysisResult:
        """模拟分析子图的结构化失败。"""
        return AnalysisResult(mode="fixture", status="error",
                              error={"code": "SOURCE_TOOL_FAILED", "message": "资料查询失败"})

    result = build_device_graph(replace(assemble(), analyze=failed)).compile().invoke(device_input)

    assert result["vision_result"].response.event_id == "event-1"
    assert result["analysis_result"].error.code == "SOURCE_TOOL_FAILED"
    assert result["outcome"].state == "failed"
    assert result["outcome"].error.code == "SOURCE_TOOL_FAILED"


def test_observation_for_another_event_is_rejected(assemble_tools, device_input):
    assemble, _ = assemble_tools
    tools = assemble()

    def wrong_event(state):
        result = tools.recognize.invoke({"request": state["input"]})
        result.response.event_id = "another-event"
        return {"result": result}

    guarded = build_orchestration_tools(RunnableLambda(wrong_event), RunnableLambda(lambda state: {}))
    result = build_device_graph(guarded).compile().invoke(device_input)

    assert result["input"].vision.request.event_id == "event-1"
    assert result["vision_result"] is None and result["analysis_result"] is None
    assert result["outcome"].state == "failed"
    assert result["outcome"].error.code == "INVALID_VISION_RESULT"


def test_analysis_interrupt_resumes_without_repeating_recognition(assemble_tools, device_input):
    assemble, provider = assemble_tools
    tools = assemble()

    @tool
    def waiting(request: AnalysisInput) -> AnalysisResult:
        """模拟分析节点等待用户确认。"""
        interrupt("请确认分析条件")
        return tools.analyze.invoke({"request": request})

    graph = build_device_graph(replace(tools, analyze=waiting)).compile(checkpointer=InMemorySaver())
    config = {"configurable": {"thread_id": "device-interrupt"}}
    pending = graph.invoke(device_input, config)
    assert pending["__interrupt__"]
    assert pending["outcome"] is None
    assert provider.calls == 1

    resumed = graph.invoke(Command(resume=True), config)
    assert resumed["analysis_result"] is not None
    assert resumed["analysis_result"].nutrition_for_weight.energy_kcal == Decimal("250.00")
    assert str(resumed["analysis_result"].nutrition_sources[0].url) == "https://example.invalid/fixture/nutrition"
    assert graph.get_state(config).next == ()
    assert provider.calls == 1


@pytest.mark.parametrize("route,label", [("health", "健康画像"), ("meal", "饮食建议")])
def test_pending_chat_tool_is_correlated_failure(assemble_tools, planner_request, route, label):
    assemble, _ = assemble_tools
    tools = assemble()
    assert getattr(tools, route).invoke({"request": planner_request}).error.code == "CONTRACT_NOT_ENABLED"

    result = build_chat_graph(tools).compile().invoke({"input": {"request": planner_request, "route": route}})

    response = result["response"]
    assert response.domain == route
    assert response.state == "failed"
    assert response.error.code == "CONTRACT_NOT_ENABLED"
    assert label in response.error.message
    assert response.invocation_id == planner_request.invocation_id
    assert response.result_ref is None and response.reply is None and response.missing_fields == []


def test_pending_night_tool_keeps_failure_distinct_from_no_change(assemble_tools, night_request):
    assemble, _ = assemble_tools
    tools = assemble()
    assert tools.night.invoke({"request": night_request}).error.code == "CONTRACT_NOT_ENABLED"

    pending = build_night_graph(tools).compile().invoke({"request": night_request})
    assert pending["response"].state == "failed"
    assert pending["response"].invocation_id == night_request.invocation_id
    assert pending["result"].inference is None

    enabled = build_night_graph(assemble(night_handler=lambda request: NightResult())).compile()
    assert enabled.invoke({"request": night_request})["response"].state == "succeeded"


def test_meal_handler_replaces_placeholder_without_changing_graph(assemble_tools, planner_request):
    assemble, _ = assemble_tools

    def plan(request, context):
        assert request == planner_request
        assert context is None
        return PlanningResult(reply="几个人吃？", missing_fields=["servings"])

    graph = build_chat_graph(assemble(meal_handler=plan)).compile()
    meal = graph.invoke({"input": {"request": planner_request, "route": "meal"}})["response"]
    assert meal.state == "needs_input" and meal.missing_fields == ["servings"]
    health = graph.invoke({"input": {"request": planner_request, "route": "health"}})["response"]
    assert health.error.code == "CONTRACT_NOT_ENABLED"


def test_chat_graph_can_add_and_resume_a_draft_processing_node(assemble_tools, planner_request):
    assemble, _ = assemble_tools
    proposal = ProposalCreate.model_validate({
        "kind": "health", "payload": {"changes": {"preferences": ["清蒸"]}, "source_text": "以后做清蒸"},
        "sources": [], "expected_versions": {"profile_version": 2},
    })
    graph = build_chat_graph(assemble(health_handler=lambda request, context: PlanningResult(proposal=proposal)))
    received = []

    def validate_draft(state):
        received.append(state["result"].proposal)
        return {}

    graph.add_node("validate_draft", validate_draft)
    graph.add_conditional_edges(
        "prepare_chat_response", lambda state: "validate_draft" if state["result"].proposal else END,
        {"validate_draft": "validate_draft", END: END},
    )
    graph.add_edge("validate_draft", END)
    compiled = graph.compile(checkpointer=InMemorySaver(), interrupt_before=["validate_draft"])
    config = {"configurable": {"thread_id": "draft-graph"}}
    compiled.invoke({"input": {"request": planner_request, "route": "health"}}, config)
    assert compiled.get_state(config).next == ("validate_draft",)
    assert received == []

    result = compiled.invoke(None, config)

    assert received == [proposal]
    assert result["response"] is None
