from datetime import datetime

from sqlalchemy import (
    JSON,
    CheckConstraint,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
)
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
        CheckConstraint("event_version >= 0", name="event_version_nonnegative"),
        UniqueConstraint("household_id", "event_id"),
        UniqueConstraint("device_id", "idempotency_key", name="uq_received_edge_events_device_key"),
    )

    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("edge_devices.id"))
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"), index=True)
    event_id: Mapped[str] = mapped_column(ID_TYPE)
    # 事件版本守卫的唯一事实来源：入库为 0，人工确认时加 1 并写回。
    event_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    task_id: Mapped[str] = mapped_column(ForeignKey("jobs.id"), unique=True)
    idempotency_key: Mapped[str] = mapped_column(String(128, collation="C"))
    payload_hash: Mapped[str] = mapped_column(String(64))
    manifest: Mapped[dict] = mapped_column(JSON)
    source: Mapped[dict | None] = mapped_column(JSON)
    crop: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    processing_result: Mapped[dict | None] = mapped_column(JSON, deferred=True)
    resolution: Mapped[dict | None] = mapped_column(JSON)
    received_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class ReceivedEdgeFrame(Base):
    """Immutable reference to the original frame the accepted crop was taken from."""

    __tablename__ = "received_edge_frames"
    __table_args__ = (UniqueConstraint("receipt_id", "frame_id"),)

    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"), index=True)
    receipt_id: Mapped[str] = mapped_column(ForeignKey("received_edge_events.id"), index=True)
    frame_id: Mapped[str] = mapped_column(ID_TYPE)
    # 整帧来源由采集端上报，没有整帧字节时只作为引用保存，不冒充已校验证据。
    source_frame_id: Mapped[str | None] = mapped_column(ID_TYPE, nullable=True)
    media_type: Mapped[str] = mapped_column(String(32))
    width: Mapped[int] = mapped_column(Integer)
    height: Mapped[int] = mapped_column(Integer)
    byte_size: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    captured_at: Mapped[datetime] = mapped_column(UTCDateTime())
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
