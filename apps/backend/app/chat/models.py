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
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.security import utcnow
from app.db.base import Base, UTCDateTime
from app.sessions.models import ID_TYPE


class Conversation(Base):
    __tablename__ = "chat_conversations"
    __table_args__ = (
        UniqueConstraint("household_id", "agent", "route_id", name="uq_chat_route"),
        CheckConstraint("CAST(agent AS BINARY) IN ('main','health')", name="agent_valid"),
        CheckConstraint("version >= 0", name="version_nonnegative"),
        Index("ix_chat_conversations_household_id_id", "household_id", "id"),
    )
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"))
    route_id: Mapped[str] = mapped_column(String(8, collation="utf8mb4_bin"))
    agent: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(String(100))
    pinned: Mapped[bool] = mapped_column(Boolean, default=False)
    version: Mapped[int] = mapped_column(Integer, default=0)
    last_task_id: Mapped[str | None] = mapped_column(ID_TYPE, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class Message(Base):
    __tablename__ = "chat_messages"
    __table_args__ = (
        UniqueConstraint("conversation_id", "sequence", name="uq_chat_message_sequence"),
        UniqueConstraint("conversation_id", "task_id", "role", name="uq_chat_message_task_role"),
        CheckConstraint("CAST(role AS BINARY) IN ('user','assistant')", name="role_valid"),
        CheckConstraint("sequence >= 0", name="sequence_nonnegative"),
    )
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("chat_conversations.id"))
    sequence: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(Text)
    task_id: Mapped[str | None] = mapped_column(ID_TYPE, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
