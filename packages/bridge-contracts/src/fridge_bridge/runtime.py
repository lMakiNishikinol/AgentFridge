"""Cloud and Web reservations. These DTOs do not run or schedule an Agent."""

from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, HttpUrl, StringConstraints, model_validator

from fridge_bridge.business import Name, ProposalBinding, ReviewStatus, Text, Version
from fridge_bridge.contracts import DTO, ID, Digest, ErrorBody, RequestID
from fridge_bridge.vision import VisionObservation, VisionRequest

RouteID = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{8}$")]
MainEntry = Literal["main"]
Query = Annotated[str, StringConstraints(min_length=1, max_length=16000, pattern=r"\S")]


class ChatRequest(DTO):
    agent: MainEntry
    route_id: RouteID | None = None
    thread_id: ID | None = None
    query: Query
    reply_to_request_id: RequestID | None = None

    @model_validator(mode="after")
    def conversation(self):
        if (self.route_id is None) != (self.thread_id is None):
            raise ValueError("Existing conversations need both server route and thread IDs")
        if self.reply_to_request_id is not None and self.thread_id is None:
            raise ValueError("Follow-up answers need an existing conversation")
        if not self.query.strip():
            raise ValueError("Query cannot be blank")
        return self


class ChatAccepted(DTO):
    request_id: RequestID
    task_id: ID
    thread_id: ID
    agent: MainEntry
    route_id: RouteID
    state: Literal["queued"]


class RuntimeIdentity(DTO):
    contract_version: Literal["business-0.2"] = "business-0.2"
    request_id: RequestID
    task_id: ID
    invocation_id: ID
    context_id: ID
    execution_not_after: AwareDatetime
    reply_deadline_at: AwareDatetime

    @model_validator(mode="after")
    def deadlines(self):
        if self.execution_not_after >= self.reply_deadline_at:
            raise ValueError("Execution deadline must not exceed response deadline")
        return self


class PlannerRequest(RuntimeIdentity):
    agent: MainEntry
    route_id: RouteID
    thread_id: ID
    checkpoint_id: ID
    query: Query
    reply_to_request_id: RequestID | None = None
    # 同一会话的历史原话（后端从 chat_rounds 下发）：运行时据此累积当次条件，
    # 不依赖容器本地 checkpoint 或进程内记忆（两者都可能不跨请求）。
    history: list[Query] = Field(default_factory=list, max_length=50)


class ReviewerRequest(RuntimeIdentity, ProposalBinding):
    planner_invocation_id: ID
    checkpoint_id: ID
    # 与 PlannerRequest 同构透传，复核不使用；保留是为了从规划请求直接派生复核身份。
    history: list[Query] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def independent(self):
        if self.invocation_id == self.planner_invocation_id:
            raise ValueError("Reviewer invocation must be independent")
        return self


class NightRequest(RuntimeIdentity):
    batch_id: ID
    expected_profile_version: Version
    evidence_refs: list[ID] = Field(min_length=1, max_length=100)
    checkpoint_id: ID


class RuntimeResponse(DTO):
    request_id: RequestID
    task_id: ID
    invocation_id: ID
    state: Literal["succeeded", "needs_input", "failed"]
    reply: Text | None
    result_ref: ID | None
    review_status: ReviewStatus
    missing_fields: list[Name] = Field(max_length=30)
    error: ErrorBody | None

    @model_validator(mode="after")
    def terminal(self):
        if (self.state == "failed") != (self.error is not None):
            raise ValueError("Only a failed response carries an error")
        if self.state == "failed" and (self.result_ref is not None or self.reply is not None):
            raise ValueError("Failure cannot advertise a proposal or answer")
        if self.state == "needs_input" and (not self.missing_fields or not self.reply):
            raise ValueError("Follow-up response needs a question and missing fields")
        if self.state == "succeeded" and self.missing_fields:
            raise ValueError("A completed response cannot need more input")
        return self


class EntryResponse(RuntimeResponse):
    """R02 entry terminal output, including the existing task display fields."""

    domain: Name
    stage: Name

    @model_validator(mode="after")
    def entry_reply(self):
        if self.state != "failed" and self.reply is None:
            raise ValueError("A completed entry or follow-up needs a reply")
        return self


# Stable design IDs: R01 is vision, R02 is the entry. Review is a separate invocation.
# These are model registries, never endpoint URLs or enabled runtime registrations.
RUNTIME_INPUTS = {
    "R01": VisionRequest,
    "R02": PlannerRequest,
    "review": ReviewerRequest,
    "night": NightRequest,
}
RUNTIME_OUTPUTS = {
    "R01": VisionObservation,
    "R02": EntryResponse,
    "review": RuntimeResponse,
    "night": RuntimeResponse,
}


class CloudImageGrant(DTO):
    """Minted by a trusted media adapter; never accepted as model/user tool arguments."""

    frame_id: ID
    media_ref: ID
    sha256: Digest
    read_url: HttpUrl = Field(repr=False)
    expires_at: AwareDatetime
    audience: ID

    @model_validator(mode="after")
    def secure_url(self):
        if self.read_url.scheme != "https" or self.read_url.username or self.read_url.password:
            raise ValueError("Cloud images require HTTPS without URL credentials")
        return self


def validate_image_grant(
    grant: CloudImageGrant, *, allowed_hosts: set[str], audience: str, now, required_until
):
    if (
        grant.read_url.host not in allowed_hosts
        or grant.audience != audience
        or not now < required_until <= grant.expires_at
    ):
        raise ValueError("MEDIA_GRANT_INVALID")


def correlate_runtime(request: RuntimeIdentity, response: RuntimeResponse):
    if (request.request_id, request.task_id, request.invocation_id) != (
        response.request_id,
        response.task_id,
        response.invocation_id,
    ):
        raise ValueError("RUNTIME_CORRELATION_INVALID")
