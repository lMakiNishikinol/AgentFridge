from datetime import datetime

from sqlalchemy import JSON, ForeignKey, LargeBinary, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.security import utcnow
from app.db.base import Base, UTCDateTime
from app.sessions.models import ID_TYPE


class EdgeDevice(Base):
    __tablename__ = "edge_devices"

    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"), index=True)
    token_digest: Mapped[str | None] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class ReceivedEdgeEvent(Base):
    """Durable W04 receipt and private evidence, committed together with its job."""

    __tablename__ = "received_edge_events"
    __table_args__ = (
        UniqueConstraint("household_id", "event_id"),
        UniqueConstraint("device_id", "idempotency_key", name="uq_received_edge_events_device_key"),
    )

    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("edge_devices.id"))
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"), index=True)
    event_id: Mapped[str] = mapped_column(ID_TYPE)
    task_id: Mapped[str] = mapped_column(ForeignKey("jobs.id"), unique=True)
    idempotency_key: Mapped[str] = mapped_column(String(128, collation="C"))
    payload_hash: Mapped[str] = mapped_column(String(64))
    manifest: Mapped[dict] = mapped_column(JSON)
    source: Mapped[dict | None] = mapped_column(JSON)
    crop: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    processing_result: Mapped[dict | None] = mapped_column(JSON, deferred=True)
    resolution: Mapped[dict | None] = mapped_column(JSON)
    received_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
