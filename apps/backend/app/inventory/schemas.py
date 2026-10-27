from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import Field, field_serializer

from app.core.protocol import DTO


class InventoryQuery(DTO):
    cursor: str | None = Field(default=None, max_length=512)
    limit: int = Field(default=20, ge=1, le=100)


class InventoryItem(DTO):
    lot_id: str
    name: str
    category: Literal["fresh", "leftover", "snack", "unknown"]
    quantity: Decimal | None
    unit: str | None
    stored_at: datetime | None
    cooked_at: datetime | None
    opened_at: datetime | None
    version: int
    information_gaps: list[str]
    risk_state: str

    @field_serializer("quantity", when_used="json")
    def decimal_string(self, value: Decimal | None):
        return format(value, "f") if value is not None else None


class InventoryData(DTO):
    inventory_version: int
    items: list[InventoryItem]
    next_cursor: str | None
