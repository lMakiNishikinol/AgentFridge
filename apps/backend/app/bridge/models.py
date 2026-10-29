from datetime import datetime

from sqlalchemy import JSON, Boolean, ForeignKey, Integer, LargeBinary, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, UTCDateTime
from app.sessions.models import ID_TYPE


class BridgeContext(Base):
    __tablename__ = "bridge_contexts"
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"), index=True)
    installation_id: Mapped[str] = mapped_column(ID_TYPE)
    task_id: Mapped[str] = mapped_column(ForeignKey("jobs.id"), index=True)
    request_id: Mapped[str] = mapped_column(String(128))
    task_attempt: Mapped[int] = mapped_column(Integer)
    versions: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime())


class GrantBinding(Base):
    __tablename__ = "bridge_grant_bindings"
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    context_id: Mapped[str] = mapped_column(ForeignKey("bridge_contexts.id"), index=True)
    registration: Mapped[dict] = mapped_column(JSON)
    registration_hash: Mapped[str] = mapped_column(ID_TYPE)
    registered: Mapped[bool] = mapped_column(Boolean, default=False)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    revoke_action_id: Mapped[str | None] = mapped_column(ID_TYPE, nullable=True)
    revoke_reason: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    revoke_synced: Mapped[bool] = mapped_column(Boolean, default=False)


class ToolReceipt(Base):
    __tablename__ = "tool_execution_receipts"
    __table_args__ = (
        UniqueConstraint("household_id", "execution_id", name="uq_bridge_receipt_execution"),
    )
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"))
    execution_id: Mapped[str] = mapped_column(ID_TYPE)
    grant_id: Mapped[str] = mapped_column(ForeignKey("bridge_grant_bindings.id"))
    tool: Mapped[str] = mapped_column(String(64))
    payload_hash: Mapped[str] = mapped_column(ID_TYPE)
    result_hash: Mapped[str] = mapped_column(ID_TYPE)
    business_result: Mapped[dict] = mapped_column(JSON)
    completed_at: Mapped[datetime] = mapped_column(UTCDateTime())


class ToolOperation(Base):
    __tablename__ = "bridge_tool_operations"
    __table_args__ = (
        UniqueConstraint("household_id", "tool", "operation_id", name="uq_bridge_tool_operation"),
    )
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"))
    tool: Mapped[str] = mapped_column(String(64))
    operation_id: Mapped[str] = mapped_column(ID_TYPE)
    payload_hash: Mapped[str] = mapped_column(ID_TYPE)
    result_data: Mapped[dict] = mapped_column(JSON)


class ServiceAudit(Base):
    __tablename__ = "bridge_service_audit"
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    receipt_id: Mapped[str] = mapped_column(ForeignKey("tool_execution_receipts.id"), unique=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"), index=True)
    actor_kind: Mapped[str] = mapped_column(String(32), default="bridge_service")
    grant_id: Mapped[str] = mapped_column(ForeignKey("bridge_grant_bindings.id"))
    context_id: Mapped[str] = mapped_column(ForeignKey("bridge_contexts.id"))
    tool: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())


class ResultOutbox(Base):
    __tablename__ = "bridge_result_outbox"
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    receipt_id: Mapped[str] = mapped_column(ForeignKey("tool_execution_receipts.id"), index=True)
    command_id: Mapped[str] = mapped_column(ID_TYPE)
    encrypted_packet: Mapped[bytes] = mapped_column(LargeBinary(length=2**24 - 1))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    blocked_code: Mapped[str | None] = mapped_column(String(64), nullable=True)


class ConnectorState(Base):
    __tablename__ = "bridge_connector_state"
    installation_id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    consumer_id: Mapped[str] = mapped_column(ID_TYPE)
    pending_claim: Mapped[dict | None] = mapped_column(JSON, nullable=True)
