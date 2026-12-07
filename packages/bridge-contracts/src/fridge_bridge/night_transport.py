"""Private connector capability. The published business-0.2 tool list is kept separate."""

from typing import Literal

from pydantic import create_model, model_validator

from fridge_bridge.business import WIRE_INPUTS, WIRE_OUTPUTS, validate_business_result
from fridge_bridge.contracts import DTO, ID, NIGHT_READ_TOOL, BusinessResult
from fridge_bridge.night_learning import (
    LearningRead,
    LearningReadResult,
    MealLearningScope,
)


class NightReadTool(DTO):
    action: Literal["scope", "read"]
    view_role: Literal["health", "meal"] = "meal"
    read: LearningRead | None = None

    @model_validator(mode="after")
    def binding(self):
        if (self.action == "read") != (self.read is not None):
            raise ValueError("读请求与操作不匹配")
        return self


class NightReadToolResult(DTO):
    scope: MealLearningScope | None = None
    learning: LearningReadResult | None = None

    @model_validator(mode="after")
    def one_result(self):
        if (self.scope is None) == (self.learning is None):
            raise ValueError("应返回一种夜间读结果")
        return self


TRANSPORT_INPUTS = {
    **WIRE_INPUTS,
    NIGHT_READ_TOOL: create_model(
        "NightReadToolCall",
        __base__=DTO,
        execution_id=(ID, ...),
        operation_id=(type(None), None),
        business=(NightReadTool, ...),
    ),
}
TRANSPORT_OUTPUTS = {
    **WIRE_OUTPUTS,
    NIGHT_READ_TOOL: create_model(
        "NightReadToolEnvelope",
        __base__=BusinessResult,
        data=(NightReadToolResult | None, ...),
    ),
}


def validate_transport_result(tool: str, value: dict, *, request_id: str):
    if tool != NIGHT_READ_TOOL:
        return validate_business_result(tool, value, request_id=request_id)
    result = TRANSPORT_OUTPUTS[tool].model_validate(value)
    if result.request_id != request_id:
        raise ValueError("Result request correlation mismatch")
    return result
