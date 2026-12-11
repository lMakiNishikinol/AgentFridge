import re
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    Field,
    StringConstraints,
    field_serializer,
    field_validator,
    model_validator,
)

from app.core.protocol import DTO
from app.nutrition.schemas import Nutrition, NutritionInput, Reason, Text, past_date


class InventoryQuery(DTO):
    cursor: str | None = Field(default=None, max_length=512)
    limit: int = Field(default=20, ge=1, le=100)
    category: Literal["fresh", "leftover", "snack", "unknown"] | None = None
    q: str | None = Field(default=None, min_length=1, max_length=100)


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
    purchased_on: date | None = None
    cooked_on: date | None = None
    opened_on: date | None = None
    expires_at: datetime | None = None
    expiry_source: str | None = None
    long_stored: bool = False
    long_storage_state: Literal["unknown", "flagged", "within_configured_window"] = "unknown"
    long_storage_days: int | None = None
    expiry_state: Literal["unknown", "not_due", "expiring", "expired"] = "unknown"
    storage_note: str = ""
    nutrition: Nutrition | None = None
    photo_url: str | None = None
    photo_urls: list[str] = Field(default_factory=list)
    photo_state: Literal["none", "evidence_only"] = "none"

    @field_serializer("quantity", when_used="json")
    def decimal_string(self, value: Decimal | None):
        return format(value, "f") if value is not None else None


class InventoryData(DTO):
    inventory_version: int
    items: list[InventoryItem]
    next_cursor: str | None


class LotCorrection(DTO):
    expected_version: int = Field(ge=0, strict=True)
    reason: Reason
    name: Text | None = None
    category: Literal["fresh", "leftover", "snack", "unknown"] | None = None
    quantity: Decimal | None = Field(default=None, gt=0, max_digits=18, decimal_places=4)
    unit: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)] | None
    ) = None
    purchased_on: date | None = None
    cooked_on: date | None = None
    opened_on: date | None = None
    expires_at: AwareDatetime | None = None
    storage_note: str | None = Field(default=None, max_length=1000)
    nutrition: NutritionInput | None = None

    _past = field_validator("purchased_on", "cooked_on", "opened_on")(past_date)

    @field_validator("quantity", mode="before", json_schema_input_type=str | None)
    @classmethod
    def quantity_string(cls, value):
        if value is not None and (
            not isinstance(value, str) or re.fullmatch(r"[0-9]+(?:\.[0-9]{1,4})?", value) is None
        ):
            raise ValueError("Quantity must be a decimal string")
        return value

    @model_validator(mode="after")
    def protect_fields(self):
        for key in ("name", "category", "storage_note"):
            if key in self.model_fields_set and getattr(self, key) is None:
                raise ValueError(f"{key} cannot be null")
        return self


class LotCorrectionData(DTO):
    item: InventoryItem
    inventory_version: int


class LotRemoval(DTO):
    expected_version: int = Field(ge=0, strict=True)
    reason: str = Field(min_length=1, max_length=1000)


class LotRemovalData(DTO):
    id: str
    removed: bool
    inventory_version: int
