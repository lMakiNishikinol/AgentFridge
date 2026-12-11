from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import Field, StringConstraints

from app.core.pagination import PageQuery
from app.core.protocol import DTO

Agent = Literal["main", "health"]
RouteId = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{8}$")]
# 先按首尾空白归一化再校验长度，纯空白文本因此按空文本拒绝。
MessageText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)
]


class ChatQuery(PageQuery):
    agent: Agent | None = None
    q: str | None = Field(default=None, min_length=1, max_length=100)
    view: Literal["active", "archived", "trash", "all"] = "active"


class ConversationSummary(DTO):
    id: RouteId
    backend_thread_id: str
    agent: Agent
    title: str
    updated_at: datetime
    pinned: bool
    folder_id: str | None = None
    archived: bool = False
    deleted_at: datetime | None = None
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
    proposal_refs: list[str] = Field(default_factory=list)
    messages: list[MessageData]
    next_cursor: str | None
    waiting_request_id: str | None = None


class PinInput(DTO):
    expected_version: int = Field(ge=0, strict=True)
    pinned: bool = Field(strict=True)


class MessageInput(DTO):
    """用户在会话里发出的一条消息；正文先做首尾空白归一化。

    补答带 ``reply_to_request_id``，只消费当前等待回合；首次提交为空。
    """

    text: MessageText
    reply_to_request_id: Annotated[
        str | None, StringConstraints(pattern=r"^[A-Za-z0-9_.:-]{1,128}$")
    ] = None


class MessageSendData(DTO):
    """一轮提交的结果：本轮回合标识、云端终态、落库的两条摘要与提案载体。

    ``request_id`` 是本轮的回合标识，补答时用新值，重复提交同一幂等键返回同一条。
    ``state``/``missing_fields`` 只存在于本轮幂等回执里，``chat_messages`` 表没有
    对应列；``proposal`` 原样透传云端结果对象。
    """

    request_id: str
    state: Literal["succeeded", "needs_input", "failed"]
    reply: str | None
    missing_fields: list[str]
    proposal: dict[str, Any] | None
    task_id: str
    thread_id: str
    # 本轮采用的输入版本，供补答（W08）续接时判断是否同一代输入。
    input_version: int
    messages: list[MessageData]


class FolderInput(DTO):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class ConversationChange(DTO):
    expected_version: int = Field(ge=0, strict=True)
    action: Literal["archive", "unarchive", "delete", "restore", "move"]
    folder_id: str | None = None


class FolderData(DTO):
    id: str
    name: str


class FolderDeleted(DTO):
    id: str
    deleted: Literal[True]
