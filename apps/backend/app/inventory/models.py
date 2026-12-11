from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, UTCDateTime
from app.sessions.models import ID_TYPE


class FoodLot(Base):
    __tablename__ = "food_lots"
    __table_args__ = (
        CheckConstraint("quantity IS NULL OR quantity >= 0", name="quantity_nonnegative"),
        CheckConstraint("version >= 0", name="version_nonnegative"),
        CheckConstraint(
            "category IN ('fresh','leftover','snack','unknown')",
            name="category_valid",
        ),
        Index("ix_food_lots_household_id_id", "household_id", "id"),
    )
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"))
    name: Mapped[str] = mapped_column(String(255))
    category: Mapped[str] = mapped_column(String(16))
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    unit: Mapped[str | None] = mapped_column(String(32), nullable=True)
    stored_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    cooked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    opened_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=0)
    removed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    information_gaps: Mapped[list[str]] = mapped_column(JSON, default=list)
    risk_state: Mapped[str] = mapped_column(String(32), default="unknown")
    purchased_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    cooked_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    opened_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    expiry_source: Mapped[str | None] = mapped_column(String(255), nullable=True)
    long_stored: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    storage_note: Mapped[str] = mapped_column(String(1000), default="", server_default="")
    nutrition: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class InventoryAdjustment(Base):
    __tablename__ = "inventory_adjustments"
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"), index=True)
    lot_id: Mapped[str] = mapped_column(ForeignKey("food_lots.id"), index=True)
    actor_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    quantity_before: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    quantity_after: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    unit_before: Mapped[str | None] = mapped_column(String(32), nullable=True)
    unit_after: Mapped[str | None] = mapped_column(String(32), nullable=True)
    delta: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    reason: Mapped[str] = mapped_column(String(1000))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
