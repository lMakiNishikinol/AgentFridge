"""本地业务下行通道的线格式（connector 侧契约，见 apps/connector/README.md）。

响应只回 `{ok, data, error}`：`request_id` 由 connector 注入并在回执里回填，本地业务
返回它反而会污染 relay 的对账口径，因此本通道不使用 Web 的 `Envelope`。业务拒绝用
2xx + `ok=false` 表达，只有传输级／鉴权级失败才返回非 2xx 错误包络。
"""

from typing import Annotated, Any, Literal

from fridge_bridge.runtime import EntryResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.core.protocol import ErrorBody

ID = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.:-]{1,64}$")]
RequestID = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.:-]{1,128}$")]

TOOLS = (
    "fridge_context",
    "fridge_proposal_create",
    "fridge_proposal_get",
    "fridge_proposal_validate",
    "fridge_review_record",
    "fridge_nutrition_estimate",
    "fridge_profile_commit",
)
WRITE_TOOLS = frozenset({"fridge_proposal_create", "fridge_review_record", "fridge_profile_commit"})


class BridgeDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class ToolCallRequest(BridgeDTO):
    """执行请求；`tool` 必须与路径一致，业务载荷另行按工具 DTO 校验。"""

    execution_id: ID
    operation_id: ID | None = None
    request_id: RequestID
    context_id: ID
    tool: str = Field(min_length=1, max_length=64)
    business: dict[str, Any] = Field(default_factory=dict)


class ToolEnvelope(BridgeDTO):
    """connector 侧 BusinessResult 的线上形态：成功必有 data，失败必有 error。"""

    ok: bool
    data: dict[str, Any] | None = None
    error: ErrorBody | None = None

    @model_validator(mode="after")
    def exclusive(self):
        if self.ok and (self.data is None or self.error is not None):
            raise ValueError("成功必须带 data 且不带 error")
        if not self.ok and (self.data is not None or self.error is None):
            raise ValueError("失败必须带 error 且不带 data")
        return self


class OperationStatus(BridgeDTO):
    """写工具对账结果：committed 时必须带回原结果，not_started 时无结果。"""

    state: Literal["committed", "not_started"]
    result: dict[str, Any] | None = None

    @model_validator(mode="after")
    def consistent(self):
        if (self.state == "committed") != (self.result is not None):
            raise ValueError("committed 必须带 result，not_started 不得带 result")
        return self


class RuntimeResultRequest(BridgeDTO):
    """agent → backend 回传：云端结果连同登记时的租约代次与输入版本一起交回。"""

    lease_generation: int = Field(ge=1, strict=True)
    input_version: int = Field(ge=0, strict=True)
    result: EntryResponse


class InvocationStatus(BridgeDTO):
    """调用对账：applied 带回原结果；in_flight 表示仍在当前租约内。"""

    state: Literal["applied", "in_flight", "not_started"]
    result: dict[str, Any] | None = None

    @model_validator(mode="after")
    def consistent(self):
        if (self.state == "applied") != (self.result is not None):
            raise ValueError("applied 必须带 result，其余状态不得带 result")
        return self
