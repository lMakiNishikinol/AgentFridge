from datetime import date, datetime

from sqlalchemy import JSON, CheckConstraint, Date, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.security import utcnow
from app.db.base import Base, UTCDateTime
from app.sessions.models import ID_TYPE


class RecipeHistory(Base):
    """Accepted recipe snapshots, written by the confirmed proposal workflow."""

    __tablename__ = "recipe_history"
    __table_args__ = (
        CheckConstraint("status IN ('accepted','prepared','eaten')", name="status_valid"),
        CheckConstraint("version >= 0", name="version_nonnegative"),
        Index("ix_recipe_history_household_id_id", "household_id", "id"),
    )
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"))
    proposal_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    result_ref: Mapped[str | None] = mapped_column(ID_TYPE, nullable=True, unique=True)
    name: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(16), default="accepted")
    mode: Mapped[str] = mapped_column(String(100), default="")
    duration: Mapped[str] = mapped_column(String(100), default="")
    description: Mapped[str] = mapped_column(String(2000), default="")
    ingredients: Mapped[list] = mapped_column(JSON, default=list)
    steps: Mapped[list] = mapped_column(JSON, default=list)
    nutrition: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    sources: Mapped[list] = mapped_column(JSON, default=list)
    version: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class Intake(Base):
    __tablename__ = "intakes"
    __table_args__ = (
        CheckConstraint("origin IN ('recipe','outside')", name="origin_valid"),
        CheckConstraint("version >= 0", name="version_nonnegative"),
        Index("ix_intakes_household_id_consumed_on", "household_id", "consumed_on"),
    )
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"))
    recorded_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    recipe_id: Mapped[str | None] = mapped_column(ForeignKey("recipe_history.id"), nullable=True)
    name: Mapped[str] = mapped_column(String(100))
    consumed_on: Mapped[date] = mapped_column(Date)
    portion: Mapped[str] = mapped_column(String(80))
    origin: Mapped[str] = mapped_column(String(16))
    nutrition: Mapped[dict] = mapped_column(JSON)
    version: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
