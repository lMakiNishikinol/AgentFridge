"""设备、主对话及夜间入口的 LangGraph 构建器。"""

from collections.abc import Callable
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
from langgraph.errors import GraphBubbleUp
from pydantic import Field, ValidationError

from fridge_agents.analysis.schemas import AnalysisInput, AnalysisResult
from fridge_agents.orchestration.tools import NightResult, OrchestrationTools, PlanningResult
from fridge_agents.vision.handoff import ObservationBinding, TrustedDecision, prepare_analysis_handoff
from fridge_agents.vision.schemas import VisionInput, VisionResult


class DeviceInput(DTO):
    vision: VisionInput
    analysis_conditions: dict[str, object] = Field(default_factory=dict)


class DeviceOutcome(DTO):
    """本轮设备处理的结果，供业务入口关联原事件后映射。"""

    state: Literal["succeeded", "waiting_user", "failed"]
    missing_fields: list[str] = Field(default_factory=list)
    error: ErrorBody | None = None


class DeviceState(TypedDict):
    input: DeviceInput
    vision_result: NotRequired[VisionResult | None]
    analysis_result: NotRequired[AnalysisResult | None]
    outcome: NotRequired[DeviceOutcome | None]
    vision_handoff_state: NotRequired[str]
    confirmed_analysis_inputs: NotRequired[tuple[AnalysisInput, ...]]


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


def build_device_graph(
    tools: OrchestrationTools,
    *,
    resolve_trusted_decision: Callable[
        [VisionInput, VisionResult], tuple[ObservationBinding, TrustedDecision] | None
    ] | None = None,
) -> StateGraph[DeviceState]:
    """单一食品身份明确时分析已有信息，保留观察及独立失败。"""

    def recognize(state: DeviceState):
        value = DeviceInput.model_validate(state["input"])
        result, outcome = None, None
        handoff_state, confirmed_inputs = "failed", ()
        try:
            result = tools.recognize.invoke({"request": value.vision})
            trusted = (resolve_trusted_decision(value.vision, result)
                       if resolve_trusted_decision is not None and result.response is not None else None)
            binding, decision = trusted if trusted is not None else (None, None)
            handoff_state, inputs = prepare_analysis_handoff(
                value.vision.request, result, binding=binding, decision=decision,
            )
            if decision is not None:
                confirmed_inputs = inputs
        except GraphBubbleUp:
            raise
        except ValueError:
            outcome = DeviceOutcome(state="failed", error=ErrorBody(
                code="INVALID_VISION_RESULT", message="识图结果校验或原事件关联失败",
            ))
        except Exception:
            outcome = DeviceOutcome(state="failed", error=ErrorBody(
                code="VISION_CALL_FAILED", message="识图调用失败",
            ))
        return {"input": value, "vision_result": result, "analysis_result": None, "outcome": outcome,
                "vision_handoff_state": handoff_state, "confirmed_analysis_inputs": confirmed_inputs}

    def after_recognition(state: DeviceState):
        result = state["vision_result"]
        if result is None or state["outcome"] is not None:
            return "finish_device"
        observation = result.response
        if (
            state["vision_handoff_state"] == "ready"
            and result.error is None
            and observation is not None
            and len(observation.items) == 1
            and observation.items[0].name
            and "leftover_confirmation" not in observation.missing_fields
            and "leftover_confirmation" not in observation.items[0].information_gaps
        ):
            return "analyze"
        return "finish_device"

    def analyze(state: DeviceState):
        value = state["input"]
        vision = state["vision_result"]
        assert vision is not None
        observation = vision.response
        assert observation is not None
        conditions = dict(value.analysis_conditions)
        if observation.items[0].category == "leftover":
            conditions["confirmed_leftover"] = True
        try:
            request = AnalysisInput.model_validate({
                **conditions,
                "request_id": value.vision.request.request_id,
                "food_name": observation.items[0].name,
            })
        except ValidationError:
            return {"outcome": DeviceOutcome(state="failed", error=ErrorBody(
                code="INVALID_ANALYSIS_INPUT", message="食品分析条件校验失败，请核对重量、保存或日期信息",
            ))}
        try:
            result = tools.analyze.invoke({"request": request})
        except GraphBubbleUp:
            raise
        except Exception:
            return {"outcome": DeviceOutcome(state="failed", error=ErrorBody(
                code="ANALYSIS_CALL_FAILED", message="食品分析调用失败",
            ))}
        return {"analysis_result": result}

    def finish_device(state: DeviceState):
        if state["outcome"] is not None:
            return {}
        if state["vision_handoff_state"] == "explicit_non_food":
            return {"outcome": DeviceOutcome(state="succeeded")}
        vision = state["vision_result"]
        assert vision is not None
        if vision.error is not None:
            return {"outcome": DeviceOutcome(
                state="failed", error=ErrorBody(**vision.error.model_dump()),
            )}
        observation = vision.response
        if observation is None:
            return {"outcome": DeviceOutcome(state="failed", error=ErrorBody(
                code="INVALID_VISION_RESULT", message="识图未返回有效观察",
            ))}
        missing = set(observation.missing_fields)
        for item in observation.items:
            missing.update(item.information_gaps)
        if len(observation.items) != 1 or not observation.items[0].name:
            missing.add("food_identity")
        analysis = state["analysis_result"]
        if analysis is not None:
            missing.update(analysis.missing_fields)
            if analysis.status == "error" or analysis.error is not None:
                error = ErrorBody(code="ANALYSIS_FAILED", message="食品分析失败")
                if analysis.error is not None:
                    error = ErrorBody(**analysis.error.model_dump())
                return {"outcome": DeviceOutcome(state="failed", missing_fields=sorted(missing), error=error)}
        outcome = "waiting_user" if missing else "succeeded"
        return {"outcome": DeviceOutcome(state=outcome, missing_fields=sorted(missing))}

    graph = StateGraph(DeviceState)
    graph.add_node("recognize", recognize)
    graph.add_node("analyze", analyze)
    graph.add_node("finish_device", finish_device)
    graph.add_edge(START, "recognize")
    graph.add_conditional_edges(
        "recognize", after_recognition, {"analyze": "analyze", "finish_device": "finish_device"},
    )
    graph.add_edge("analyze", "finish_device")
    graph.add_edge("finish_device", END)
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
