from datetime import datetime
from decimal import Decimal

from sqlalchemy import JSON, CheckConstraint, ForeignKey, Index, Integer, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, UTCDateTime
from app.sessions.models import ID_TYPE


class FoodLot(Base):
    __tablename__ = "food_lots"
    __table_args__ = (
        CheckConstraint("quantity IS NULL OR quantity >= 0", name="quantity_nonnegative"),
        CheckConstraint("version >= 0", name="version_nonnegative"),
        CheckConstraint(
            "CAST(category AS BINARY) IN ('fresh','leftover','snack','unknown')",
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
    information_gaps: Mapped[list[str]] = mapped_column(JSON, default=list)
    risk_state: Mapped[str] = mapped_column(String(32), default="unknown")
