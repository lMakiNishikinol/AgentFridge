from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.security import utcnow
from app.db.base import Base, UTCDateTime
from app.sessions.models import ID_TYPE

REQUEST_ID_TYPE = String(128, collation="C")


class ChatFolder(Base):
    __tablename__ = "chat_folders"
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"), index=True)
    name: Mapped[str] = mapped_column(String(80))


class Conversation(Base):
    __tablename__ = "chat_conversations"
    __table_args__ = (
        UniqueConstraint("household_id", "agent", "route_id", name="uq_chat_route"),
        CheckConstraint("agent IN ('main','health')", name="agent_valid"),
        CheckConstraint("version >= 0", name="version_nonnegative"),
        Index("ix_chat_conversations_household_id_id", "household_id", "id"),
    )
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"))
    route_id: Mapped[str] = mapped_column(String(8, collation="C"))
    agent: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(String(100))
    pinned: Mapped[bool] = mapped_column(Boolean, default=False)
    folder_id: Mapped[str | None] = mapped_column(ForeignKey("chat_folders.id"))
    archived: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    version: Mapped[int] = mapped_column(Integer, default=0)
    last_task_id: Mapped[str | None] = mapped_column(ID_TYPE, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class Message(Base):
    __tablename__ = "chat_messages"
    __table_args__ = (
        UniqueConstraint("conversation_id", "sequence", name="uq_chat_message_sequence"),
        UniqueConstraint(
            "conversation_id", "request_id", "role", name="uq_chat_message_round_role"
        ),
        CheckConstraint("role IN ('user','assistant')", name="role_valid"),
        CheckConstraint("sequence >= 0", name="sequence_nonnegative"),
    )
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("chat_conversations.id"))
    sequence: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(Text)
    task_id: Mapped[str | None] = mapped_column(ID_TYPE, nullable=True)
    # 回合身份：同一回合只允许一条 user 和一条 assistant；补答是新的回合。
    request_id: Mapped[str | None] = mapped_column(REQUEST_ID_TYPE, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class ChatRound(Base):
    """一次 W08 提交回合的持久记录，等待回合由部分唯一索引保证唯一。

    ``operation_identity`` 是 Idempotency-Key 的动作身份（与 ``operations`` 主键同值），
    同一回合的幂等回执按它命中即返回；``state='waiting_user'`` 的行就是补答要消费的
    当前等待回合。
    """

    __tablename__ = "chat_rounds"
    __table_args__ = (
        CheckConstraint(
            "state IN ('queued','waiting_user','applied','replied','superseded','failed')",
            name="state",
        ),
        CheckConstraint("input_version >= 0 AND conversation_version >= 0", name="versions"),
        UniqueConstraint("invocation_id", name="uq_chat_rounds_invocation_id"),
        UniqueConstraint("operation_identity", name="uq_chat_round_operation_identity"),
        Index("ix_chat_rounds_conversation_id", "conversation_id"),
        Index("ix_chat_rounds_task_id", "task_id"),
        # 同一会话只允许一个当前等待回合。
        Index(
            "uq_chat_round_waiting",
            "conversation_id",
            unique=True,
            postgresql_where=text("state = 'waiting_user'"),
        ),
    )
    request_id: Mapped[str] = mapped_column(REQUEST_ID_TYPE, primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"))
    conversation_id: Mapped[str] = mapped_column(ForeignKey("chat_conversations.id"))
    invocation_id: Mapped[str] = mapped_column(ForeignKey("job_invocations.id"))
    task_id: Mapped[str] = mapped_column(ForeignKey("jobs.id"))
    thread_id: Mapped[str] = mapped_column(ID_TYPE)
    request_text: Mapped[str] = mapped_column(Text)
    reply_to_request_id: Mapped[str | None] = mapped_column(REQUEST_ID_TYPE, nullable=True)
    request_digest: Mapped[str] = mapped_column(String(64))
    context_id: Mapped[str | None] = mapped_column(ID_TYPE, nullable=True)
    operation_identity: Mapped[str] = mapped_column(String(64, collation="C"))
    input_version: Mapped[int] = mapped_column(Integer)
    conversation_version: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(16))
    reply_deadline_at: Mapped[datetime] = mapped_column(UTCDateTime())
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    consumed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
