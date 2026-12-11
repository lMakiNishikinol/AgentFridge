from datetime import datetime

from sqlalchemy import JSON, CheckConstraint, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.security import utcnow
from app.db.base import Base, UTCDateTime
from app.model_settings.constants import MODEL_NAME_MAX_LENGTH, SINGLETON_ID
from app.sessions.models import ID_TYPE


class ModelSettings(Base):
    """单行模型配置；NULL 表示该字段未覆盖，读取时回落到 AF_DEFAULT_* 默认值。"""

    __tablename__ = "model_settings"
    __table_args__ = (CheckConstraint(f"id = '{SINGLETON_ID}'", name="singleton"),)
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    vision_model: Mapped[str | None] = mapped_column(String(MODEL_NAME_MAX_LENGTH))
    chat_model: Mapped[str | None] = mapped_column(String(MODEL_NAME_MAX_LENGTH))
    embedding_model: Mapped[str | None] = mapped_column(String(MODEL_NAME_MAX_LENGTH))
    connections: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_by: Mapped[str] = mapped_column(ID_TYPE)
