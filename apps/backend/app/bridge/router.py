"""本地业务下行路由：`POST /v1/tools/{tool}` 与 `GET /v1/operations/{operation_id}`。

分派表与 connector 的固定表一致（`apps/connector/connector_app/dispatch.py`），不在表内的
工具一律 404，绝不按请求体内容改换调用目标。写工具必须携带 operation_id，读工具不得
携带；这条边界由共享契约的 `validate_tool_input` 统一裁决。
"""

from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Path, Query, Request
from fridge_bridge.contracts import ToolInput, validate_tool_input

from app.bridge.auth import ServiceToken
from app.bridge.schemas import (
    TOOLS,
    WRITE_TOOLS,
    InvocationStatus,
    OperationStatus,
    RuntimeResultRequest,
    ToolCallRequest,
    ToolEnvelope,
)
from app.bridge.tools import (
    ToolCall,
    fridge_context,
    fridge_nutrition_estimate,
    fridge_profile_commit,
    fridge_proposal_create,
    fridge_proposal_get,
    fridge_proposal_validate,
    fridge_review_record,
    lookup_operation,
)
from app.chat.schemas import MessageSendData
from app.chat.service import apply_runtime_result, lookup_invocation
from app.core.errors import AppError

router = APIRouter(prefix="/v1", tags=["bridge"])

_HANDLERS: dict[str, Callable[..., ToolEnvelope]] = {
    "fridge_context": fridge_context,
    "fridge_proposal_create": fridge_proposal_create,
    "fridge_proposal_get": fridge_proposal_get,
    "fridge_proposal_validate": fridge_proposal_validate,
    "fridge_review_record": fridge_review_record,
    "fridge_nutrition_estimate": fridge_nutrition_estimate,
    "fridge_profile_commit": fridge_profile_commit,
}


@router.post("/tools/{tool}", response_model=ToolEnvelope)
def execute_tool(
    tool: str, body: ToolCallRequest, request: Request, _: ServiceToken
) -> ToolEnvelope:
    if tool not in TOOLS:
        raise AppError(404, "NOT_FOUND", "工具不在固定分派表内")
    if body.tool != tool:
        raise AppError(400, "VALIDATION_ERROR", "路径工具与请求体工具不一致")
    call = ToolInput(
        execution_id=body.execution_id,
        operation_id=body.operation_id,
        business=body.business,
    )
    try:
        validate_tool_input(tool, call)
    except ValueError as exc:
        # 契约层拒绝：写工具缺 operation_id、读工具多带 operation_id、或注入传输权威字段。
        raise AppError(
            422,
            "VALIDATION_ERROR",
            "请求字段不符合下行契约",
            details={"reason": str(exc)[:200]},
        ) from None
    invocation = ToolCall(
        execution_id=call.execution_id,
        operation_id=call.operation_id,
        request_id=body.request_id,
        context_id=body.context_id,
        business=call.business,
    )
    return _HANDLERS[tool](
        request.app.state.session_factory, request.app.state.settings, invocation
    )


@router.get(
    "/operations/{operation_id}", response_model=OperationStatus, response_model_exclude_none=True
)
def operation_state(
    operation_id: Annotated[str, Path(pattern=r"^[A-Za-z0-9_.:-]{1,64}$")],
    request: Request,
    _: ServiceToken,
    tool: Annotated[str, Query(min_length=1, max_length=64)],
    execution_id: Annotated[str, Query(min_length=1, max_length=64)],
) -> OperationStatus:
    """写工具对账。判定只看 operation_id；execution_id 只作调用方关联，不参与查找。"""
    if tool not in WRITE_TOOLS:
        raise AppError(400, "VALIDATION_ERROR", "只有写工具需要按 operation_id 对账")
    payload: dict[str, Any] = lookup_operation(
        request.app.state.session_factory,
        request.app.state.settings,
        tool=tool,
        operation_id=operation_id,
    )
    return OperationStatus.model_validate(payload)


@router.post("/runtime/results", response_model=MessageSendData)
def runtime_result(
    body: RuntimeResultRequest, request: Request, _: ServiceToken
) -> MessageSendData:
    """W09／W13 回传：云端结果写回已登记的当前调用并推进任务状态。"""
    return apply_runtime_result(
        request.app.state.session_factory,
        body.lease_generation,
        body.input_version,
        body.result,
    )


@router.get("/runtime/invocations/{invocation_id}", response_model=InvocationStatus)
def runtime_invocation(
    invocation_id: Annotated[str, Path(pattern=r"^[A-Za-z0-9_.:-]{1,64}$")],
    request: Request,
    _: ServiceToken,
) -> InvocationStatus:
    """未知写入对账：沿用 operations 口径，只按已登记的 invocation 判定。"""
    return InvocationStatus.model_validate(
        lookup_invocation(request.app.state.session_factory, invocation_id)
    )
