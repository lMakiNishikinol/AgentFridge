from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from app.core.pagination import PageQuery
from app.core.protocol import DTO

Agent = Literal["main", "health"]
RouteId = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{8}$")]


class ChatQuery(PageQuery):
    agent: Agent | None = None
    q: str | None = Field(default=None, min_length=1, max_length=100)


class ConversationSummary(DTO):
    id: RouteId
    backend_thread_id: str
    agent: Agent
    title: str
    updated_at: datetime
    pinned: bool
    version: int
    task_id: str | None


class ConversationPage(DTO):
    items: list[ConversationSummary]
    next_cursor: str | None


class MessageData(DTO):
    id: str
    role: Literal["user", "assistant"]
    content: str
    created_at: datetime


class ConversationData(ConversationSummary):
    messages: list[MessageData]
    next_cursor: str | None


class PinInput(DTO):
    expected_version: int = Field(ge=0, strict=True)
    pinned: bool = Field(strict=True)
