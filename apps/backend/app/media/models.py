from datetime import datetime

from sqlalchemy import ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.security import utcnow
from app.db.base import Base, UTCDateTime
from app.sessions.models import ID_TYPE


class LotPhoto(Base):
    __tablename__ = "lot_photos"
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"), index=True)
    lot_id: Mapped[str] = mapped_column(ForeignKey("food_lots.id"), index=True)
    media_type: Mapped[str] = mapped_column(String(32))
    digest: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class EdgeEventMedia(Base):
    """媒体记录：把签发出去的 media_ref 与已校验摘要绑定。

    图片字节只有一份，保存在 ``received_edge_events.crop``；本表只记录引用与摘要，
    避免同一裁剪图在库里出现两份可能不一致的副本。
    """

    __tablename__ = "edge_event_media"
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"), index=True)
    receipt_id: Mapped[str] = mapped_column(ForeignKey("received_edge_events.id"), unique=True)
    frame_id: Mapped[str] = mapped_column(ID_TYPE)
    media_type: Mapped[str] = mapped_column(String(32))
    digest: Mapped[str] = mapped_column(String(64))
    byte_size: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
