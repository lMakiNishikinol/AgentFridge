import hashlib
import json
from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
    model_validator,
)

ID = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.:-]{1,64}$")]
RequestID = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.:-]{1,128}$")]
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
ToolName = Literal[
    "fridge_context",
    "fridge_proposal_create",
    "fridge_proposal_get",
    "fridge_proposal_validate",
    "fridge_review_record",
    "fridge_nutrition_estimate",
    "fridge_profile_commit",
]
NIGHT_READ_TOOL = "fridge_night_learning_read"
TransportToolName = ToolName | Literal["fridge_night_learning_read"]
Role = Literal["planner", "reviewer", "night"]
TOOLS = tuple(ToolName.__args__)
WRITE_TOOLS = frozenset(
    {"fridge_proposal_create", "fridge_review_record", "fridge_profile_commit"}
)
ROLE_TOOLS = {
    "planner": frozenset(
        {
            "fridge_context",
            "fridge_proposal_create",
            "fridge_proposal_get",
            "fridge_proposal_validate",
            "fridge_nutrition_estimate",
            NIGHT_READ_TOOL,
        }
    ),
    "reviewer": frozenset(
        {
            "fridge_context",
            "fridge_proposal_get",
            "fridge_proposal_validate",
            "fridge_review_record",
        }
    ),
    "night": frozenset(
        {
            "fridge_context",
            "fridge_proposal_create",
            "fridge_proposal_get",
            "fridge_proposal_validate",
            "fridge_profile_commit",
        }
    ),
}


class DTO(BaseModel):
    model_config = ConfigDict(
        extra="forbid", hide_input_in_errors=True, allow_inf_nan=False
    )


def canonical(value) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )


def digest(value) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def token_hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class ErrorBody(DTO):
    code: str
    message: str
    details: dict[str, JsonValue] | None = None


class BusinessResult(DTO):
    ok: bool = Field(strict=True)
    request_id: RequestID
    data: dict[str, JsonValue] | None
    error: ErrorBody | None

    @model_validator(mode="after")
    def exclusive(self):
        if self.ok and (self.data is None or self.error is not None):
            raise ValueError("A success needs data and no error")
        if not self.ok and (self.data is not None or self.error is None):
            raise ValueError("A failure needs an error and no data")
        return self


class GrantRegistration(DTO):
    grant_id: ID
    request_id: RequestID
    task_id: ID
    invocation_id: ID
    context_id: ID
    role: Role
    allowed_tools: list[TransportToolName] = Field(min_length=1, max_length=8)
    allowed_kinds: list[Literal["meal", "health", "profile_inference"]] = Field(
        default_factory=list, max_length=3
    )
    result_refs: list[ID] = Field(default_factory=list, max_length=20)
    # 长期运行的服务 grant：请求轮次内新产生的 result_ref 在签发 grant 时还不存在，
    # 无法预先绑定。显式打开后只跳过引用范围校验，角色与工具范围仍然生效。
    allow_any_result_ref: bool = Field(default=False, strict=True)
    batch_id: ID | None = None
    token_sha256: Digest
    expires_at: AwareDatetime

    @model_validator(mode="after")
    def permitted(self):
        if (
            len(set(self.allowed_tools)) != len(self.allowed_tools)
            or not set(self.allowed_tools) <= ROLE_TOOLS[self.role]
        ):
            raise ValueError("Tools exceed the role or contain duplicates")
        self.allowed_tools = sorted(self.allowed_tools)
        self.allowed_kinds = sorted(set(self.allowed_kinds))
        self.result_refs = sorted(set(self.result_refs))
        if self.role == "planner" and "profile_inference" in self.allowed_kinds:
            raise ValueError("Planner cannot commit background inference")
        if self.role == "night" and set(self.allowed_kinds) - {"profile_inference"}:
            raise ValueError("Night grant cannot change explicit targets")
        if self.role == "reviewer" and not self.result_refs and not self.allow_any_result_ref:
            raise ValueError("Reviewer must be bound to proposal references")
        if (
            "fridge_profile_commit" in self.allowed_tools
            and self.batch_id is None
            and not self.allow_any_result_ref
        ):
            raise ValueError("A profile commit requires a batch")
        return self


class ToolInput(DTO):
    execution_id: ID
    operation_id: ID | None = None
    business: dict[str, JsonValue] = Field(default_factory=dict)


def validate_tool_input(tool: str, value: ToolInput):
    from fridge_bridge.business import BUSINESS_INPUTS

    if tool == NIGHT_READ_TOOL:
        from fridge_bridge.night_transport import NightReadTool

        if value.operation_id is not None:
            raise ValueError("Reads cannot supply an operation ID")
        value.business = NightReadTool.model_validate(value.business).model_dump(
            mode="json"
        )
        return
    if tool not in BUSINESS_INPUTS:
        raise ValueError("Unknown tool")
    if (tool in WRITE_TOOLS) != (value.operation_id is not None):
        raise ValueError(
            "Write tools require an operation ID; reads must not supply one"
        )
    if tool == "fridge_context" and value.business:
        raise ValueError("Context tool has no model-supplied arguments")
    forbidden = {
        "household_id",
        "device_id",
        "grant_id",
        "role",
        "context_id",
        "request_id",
        "task_id",
        "url",
        "sql",
        "shell",
    }
    if forbidden.intersection(value.business):
        raise ValueError("Transport authority cannot be supplied as business arguments")
    value.business = (
        BUSINESS_INPUTS[tool].model_validate(value.business).model_dump(mode="json")
    )


def command_hash(grant: GrantRegistration, tool: TransportToolName, call: ToolInput):
    return digest(
        {
            "protocol": "0.1",
            "grant_id": grant.grant_id,
            "context_id": grant.context_id,
            "request_id": grant.request_id,
            "task_id": grant.task_id,
            "invocation_id": grant.invocation_id,
            "tool": tool,
            **call.model_dump(mode="json"),
        }
    )


class ClaimInput(DTO):
    claim_id: ID
    consumer_id: ID
    wait_seconds: float = Field(default=15, ge=0, le=15, allow_inf_nan=False)
    max_items: Literal[1] = 1
    bridge_protocol: Literal["0.1"] = "0.1"


class Delivery(DTO):
    command_id: ID
    execution_id: ID
    grant_id: ID
    request_id: RequestID
    task_id: ID
    invocation_id: ID
    context_id: ID
    tool: TransportToolName
    operation_id: ID | None
    arguments: dict[str, JsonValue]
    payload_hash: Digest
    delivery_attempt: int = Field(ge=1, strict=True)
    lease_token: str = Field(min_length=20, max_length=160, repr=False)
    accepted_at: AwareDatetime
    lease_until: AwareDatetime
    execution_not_after: AwareDatetime
    reply_deadline_at: AwareDatetime


class Renewal(DTO):
    execution_id: ID
    delivery_attempt: int = Field(ge=1, strict=True)
    lease_token: str = Field(min_length=20, max_length=160, repr=False)


class ResultSubmission(Renewal):
    payload_hash: Digest
    receipt_id: ID
    completed_at: AwareDatetime
    result_hash: Digest
    business_result: BusinessResult


class Heartbeat(DTO):
    consumer_id: ID
    capabilities: list[TransportToolName] = Field(max_length=8)
    backend_ready: bool = Field(strict=True)
    bridge_protocol: Literal["0.1"] = "0.1"
    pending_results: int = Field(default=0, ge=0, strict=True)


class RevokeInput(DTO):
    action_id: ID
    reason: str = Field(min_length=1, max_length=1000)


def json_time(value: datetime):
    return value.isoformat()
