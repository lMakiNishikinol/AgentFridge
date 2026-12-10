from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.security import utcnow
from app.db.base import Base, UTCDateTime

ID_TYPE = String(64, collation="C")


class Household(Base):
    __tablename__ = "households"
    __table_args__ = (
        CheckConstraint("inventory_version >= 0", name="inventory_version_nonnegative"),
        CheckConstraint("profile_version >= 0", name="profile_version_nonnegative"),
        CheckConstraint("recipes_version >= 0", name="recipes_version_nonnegative"),
        CheckConstraint("input_version >= 0", name="input_version_nonnegative"),
    )
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    inventory_version: Mapped[int] = mapped_column(Integer, default=0)
    profile_version: Mapped[int] = mapped_column(Integer, default=0)
    recipes_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # 规划输入版本：家庭写事务统一 +1（见 core.mutations），chat 不再派生。
    input_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"), index=True)
    account: Mapped[str] = mapped_column(String(128, collation="C"), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class UserSession(Base):
    __tablename__ = "user_sessions"
    __table_args__ = (Index("ix_user_sessions_expires_at", "expires_at"),)
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    token_digest: Mapped[str] = mapped_column(String(64, collation="C"), unique=True)
    csrf_token: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime())
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class LoginBucket(Base):
    __tablename__ = "login_buckets"
    __table_args__ = (CheckConstraint("attempts > 0", name="attempts_positive"),)
    key_digest: Mapped[str] = mapped_column(String(64, collation="C"), primary_key=True)
    attempts: Mapped[int] = mapped_column(Integer)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
