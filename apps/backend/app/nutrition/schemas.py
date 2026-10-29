from datetime import date
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import Field, StringConstraints, model_validator

from app.core.protocol import DTO
from app.core.security import utcnow

DecimalString = Annotated[
    str, StringConstraints(pattern=r"^[0-9]{1,10}(?:\.[0-9]{1,4})?$", max_length=15)
]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
Basis = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
NUTRIENTS = ("energy", "protein", "fat", "carbs", "sodium")
UNITS = {"energy": "kcal", "protein": "g", "fat": "g", "carbs": "g", "sodium": "mg"}


class Nutrition(DTO):
    energy: DecimalString | None = None
    protein: DecimalString | None = None
    fat: DecimalString | None = None
    carbs: DecimalString | None = None
    sodium: DecimalString | None = None
    basis: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    source: str = Field(min_length=1, max_length=255)
    basis_kind: Literal["unspecified", "per_100g", "per_serving", "batch", "actual_portion"] = (
        "unspecified"
    )


class NutritionInput(DTO):
    energy: DecimalString | None = None
    protein: DecimalString | None = None
    fat: DecimalString | None = None
    carbs: DecimalString | None = None
    sodium: DecimalString | None = None
    basis: Basis

    def explicit(self):
        return Nutrition(**self.model_dump(), source="user_explicit")


def business_today():
    return utcnow().astimezone(ZoneInfo("Asia/Shanghai")).date()


class DateRange(DTO):
    start: date = Field(default_factory=business_today)
    end: date = Field(default_factory=business_today)

    @model_validator(mode="after")
    def valid_range(self):
        if self.end < self.start or (self.end - self.start).days > 92:
            raise ValueError("Date range must be ordered and at most 93 days")
        return self


def past_date(value):
    if value is not None and value > business_today():
        raise ValueError("Date cannot be in the future")
    return value
