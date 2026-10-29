from datetime import datetime

from sqlalchemy import JSON, Boolean, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from relay_app.db import Base, UTCDateTime

ID = String(64, collation="utf8mb4_bin")


class Installation(Base):
    __tablename__ = "relay_installations"
    id: Mapped[str] = mapped_column(ID, primary_key=True)
    coordinator_hash: Mapped[str] = mapped_column(ID, unique=True)
    connector_hash: Mapped[str] = mapped_column(ID, unique=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    capabilities: Mapped[list] = mapped_column(JSON, default=list)
    backend_ready: Mapped[bool] = mapped_column(Boolean, default=False)
    last_seen: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    consumer_id: Mapped[str | None] = mapped_column(ID, nullable=True)


class Grant(Base):
    __tablename__ = "relay_grants"
    id: Mapped[str] = mapped_column(ID, primary_key=True)
    installation_id: Mapped[str] = mapped_column(ForeignKey("relay_installations.id"), index=True)
    token_hash: Mapped[str] = mapped_column(ID, unique=True)
    registration: Mapped[dict] = mapped_column(JSON)
    registration_hash: Mapped[str] = mapped_column(ID)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime())
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    revoke_hash: Mapped[str | None] = mapped_column(ID, nullable=True)


class Command(Base):
    __tablename__ = "relay_commands"
    __table_args__ = (
        UniqueConstraint("installation_id", "execution_id", name="uq_relay_execution"),
        Index("ix_relay_queue", "installation_id", "delivery_state", "accepted_at"),
    )
    id: Mapped[str] = mapped_column(ID, primary_key=True)
    installation_id: Mapped[str] = mapped_column(ForeignKey("relay_installations.id"))
    grant_id: Mapped[str] = mapped_column(ForeignKey("relay_grants.id"))
    execution_id: Mapped[str] = mapped_column(ID)
    tool: Mapped[str] = mapped_column(String(64))
    call: Mapped[dict] = mapped_column(JSON)
    payload_hash: Mapped[str] = mapped_column(ID)
    delivery_state: Mapped[str] = mapped_column(String(16), default="queued")
    outcome: Mapped[str] = mapped_column(String(16), default="not_started")
    waiter_state: Mapped[str] = mapped_column(String(16), default="waiting")
    attempt: Mapped[int] = mapped_column(Integer, default=0)
    accepted_at: Mapped[datetime] = mapped_column(UTCDateTime())
    execution_not_after: Mapped[datetime] = mapped_column(UTCDateTime())
    reply_deadline_at: Mapped[datetime] = mapped_column(UTCDateTime())
    reconcile_until: Mapped[datetime] = mapped_column(UTCDateTime())


class Claim(Base):
    __tablename__ = "relay_claims"
    id: Mapped[str] = mapped_column(ID, primary_key=True)
    installation_id: Mapped[str] = mapped_column(ForeignKey("relay_installations.id"), index=True)
    consumer_id: Mapped[str] = mapped_column(ID)
    request_hash: Mapped[str] = mapped_column(ID)
    state: Mapped[str] = mapped_column(String(16), default="waiting")
    wait_until: Mapped[datetime] = mapped_column(UTCDateTime())
    delivery_id: Mapped[str | None] = mapped_column(ID, nullable=True)


class DeliveryRow(Base):
    __tablename__ = "relay_deliveries"
    __table_args__ = (UniqueConstraint("command_id", "attempt", name="uq_relay_delivery_attempt"),)
    id: Mapped[str] = mapped_column(ID, primary_key=True)
    command_id: Mapped[str] = mapped_column(ForeignKey("relay_commands.id"), index=True)
    claim_id: Mapped[str] = mapped_column(ID)
    consumer_id: Mapped[str] = mapped_column(ID)
    attempt: Mapped[int] = mapped_column(Integer)
    key_id: Mapped[str] = mapped_column(String(64))
    issued_at: Mapped[datetime] = mapped_column(UTCDateTime())
    initial_lease_until: Mapped[datetime] = mapped_column(UTCDateTime())
    lease_until: Mapped[datetime] = mapped_column(UTCDateTime())


class Result(Base):
    __tablename__ = "relay_results"
    command_id: Mapped[str] = mapped_column(ForeignKey("relay_commands.id"), primary_key=True)
    receipt_id: Mapped[str] = mapped_column(ID)
    result_hash: Mapped[str] = mapped_column(ID)
    business_result: Mapped[dict] = mapped_column(JSON)
    completed_at: Mapped[datetime] = mapped_column(UTCDateTime())
    received_at: Mapped[datetime] = mapped_column(UTCDateTime())
    mode: Mapped[str] = mapped_column(String(24))


class ResultConflict(Base):
    __tablename__ = "relay_result_conflicts"
    id: Mapped[str] = mapped_column(ID, primary_key=True)
    command_id: Mapped[str] = mapped_column(ForeignKey("relay_commands.id"), index=True)
    expected_hash: Mapped[str] = mapped_column(ID)
    received_hash: Mapped[str] = mapped_column(ID)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
