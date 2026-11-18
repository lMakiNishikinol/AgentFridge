"""设备、主对话及夜间入口的 LangGraph 构建器。"""

from typing import Literal, NotRequired, TypedDict

from fridge_bridge.business import ContextResult
from fridge_bridge.contracts import DTO, ErrorBody
from fridge_bridge.runtime import (
    EntryResponse,
    NightRequest,
    PlannerRequest,
    RuntimeIdentity,
    RuntimeResponse,
)
from langgraph.graph import END, START, StateGraph
from pydantic import Field

from fridge_agents.analysis.schemas import AnalysisInput, AnalysisResult
from fridge_agents.orchestration.tools import NightResult, OrchestrationTools, PlanningResult
from fridge_agents.vision.schemas import VisionInput, VisionResult


class DeviceInput(DTO):
    vision: VisionInput
    analysis_conditions: dict[str, object] = Field(default_factory=dict)


class DeviceState(TypedDict):
    input: DeviceInput
    vision_result: NotRequired[VisionResult]
    analysis_result: NotRequired[AnalysisResult | None]


class ChatInput(DTO):
    request: PlannerRequest
    route: Literal["health", "meal"]
    context: ContextResult | None = None


class ChatState(TypedDict):
    input: ChatInput
    result: NotRequired[PlanningResult]
    response: NotRequired[EntryResponse | None]


class NightState(TypedDict):
    request: NightRequest
    result: NotRequired[NightResult]
    response: NotRequired[RuntimeResponse | None]


def _response(
    request: RuntimeIdentity,
    *,
    reply: str | None = None,
    missing_fields: list[str] | None = None,
    error: ErrorBody | None = None,
) -> RuntimeResponse:
    state = "succeeded"
    if error is not None:
        state = "failed"
    elif missing_fields:
        state = "needs_input"
    return RuntimeResponse(
        request_id=request.request_id,
        task_id=request.task_id,
        invocation_id=request.invocation_id,
        state=state,
        reply=reply,
        result_ref=None,
        review_status="not_required",
        missing_fields=missing_fields or [],
        error=error,
    )


def build_device_graph(tools: OrchestrationTools) -> StateGraph[DeviceState]:
    """单图识别后，仅对明确命名的单个物体继续分析。"""

    def recognize(state: DeviceState):
        value = DeviceInput.model_validate(state["input"])
        result = tools.recognize.invoke({"request": value.vision})
        return {"input": value, "vision_result": result, "analysis_result": None}

    def after_recognition(state: DeviceState):
        result = state["vision_result"]
        observation = result.response
        if (
            result.error is None
            and observation is not None
            and observation.state == "identified"
            and len(observation.items) == 1
        ):
            return "analyze"
        return END

    def analyze(state: DeviceState):
        value = state["input"]
        observation = state["vision_result"].response
        assert observation is not None
        request = AnalysisInput.model_validate({
            **value.analysis_conditions,
            "request_id": value.vision.request.request_id,
            "food_name": observation.items[0].name,
        })
        return {"analysis_result": tools.analyze.invoke({"request": request})}

    graph = StateGraph(DeviceState)
    graph.add_node("recognize", recognize)
    graph.add_node("analyze", analyze)
    graph.add_edge(START, "recognize")
    graph.add_conditional_edges("recognize", after_recognition, {"analyze": "analyze", END: END})
    graph.add_edge("analyze", END)
    return graph


def build_chat_graph(tools: OrchestrationTools) -> StateGraph[ChatState]:
    """R02 骨架，由调用方传入授权后确定的分支。"""

    def route_chat(state: ChatState):
        return {"input": ChatInput.model_validate(state["input"])}

    def health(state: ChatState):
        value = state["input"]
        return {"result": tools.health.invoke({"request": value.request, "context": value.context})}

    def meal(state: ChatState):
        value = state["input"]
        return {"result": tools.meal.invoke({"request": value.request, "context": value.context})}

    def prepare_chat_response(state: ChatState):
        value = state["input"]
        result = state["result"]
        if result.proposal is not None:
            return {"response": None}
        response = _response(
            value.request, reply=result.reply, missing_fields=result.missing_fields, error=result.error,
        )
        return {"response": EntryResponse(**response.model_dump(), domain=value.route, stage="planning")}

    graph = StateGraph(ChatState)
    graph.add_node("route_chat", route_chat)
    graph.add_node("health", health)
    graph.add_node("meal", meal)
    graph.add_node("prepare_chat_response", prepare_chat_response)
    graph.add_edge(START, "route_chat")
    graph.add_conditional_edges(
        "route_chat", lambda state: state["input"].route, {"health": "health", "meal": "meal"},
    )
    graph.add_edge("health", "prepare_chat_response")
    graph.add_edge("meal", "prepare_chat_response")
    return graph


def build_night_graph(tools: OrchestrationTools) -> StateGraph[NightState]:
    """独立的 night 入口，推测留待 T07 写回节点处理。"""

    def night(state: NightState):
        request = NightRequest.model_validate(state["request"])
        return {"request": request, "result": tools.night.invoke({"request": request})}

    def prepare_night_response(state: NightState):
        result = state["result"]
        if result.inference is not None:
            return {"response": None}
        reply = "本批次无偏好变更" if result.error is None else None
        return {"response": _response(state["request"], reply=reply, error=result.error)}

    graph = StateGraph(NightState)
    graph.add_node("night", night)
    graph.add_node("prepare_night_response", prepare_night_response)
    graph.add_edge(START, "night")
    graph.add_edge("night", "prepare_night_response")
    return graph
