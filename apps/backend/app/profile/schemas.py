from datetime import datetime
from typing import Literal

from pydantic import Field, field_validator

from app.core.protocol import DTO
from app.nutrition.schemas import DecimalString


class HealthTarget(DTO):
    label: str
    value: DecimalString | None
    unit: str
    source: str
    confirmed_at: datetime | None = None


class InferredNeed(DTO):
    title: str
    description: str
    source: str
    evidence_refs: list[str]
    updated_at: datetime | None = None
    state: Literal["pending_confirmation"] = "pending_confirmation"


class ReferenceNeed(DTO):
    title: str
    description: str
    source: str
    state: Literal["reference"] = "reference"


class DefaultReference(DTO):
    config_version: str
    applicable_to: str
    source: str
    targets: list[HealthTarget]
    needs: list[ReferenceNeed]

    @field_validator("targets")
    @classmethod
    def no_universal_numeric_targets(cls, targets):
        if any(target.value is not None for target in targets):
            raise ValueError("Default adults reference cannot set universal numeric targets")
        return targets


class ProfileData(DTO):
    profile_version: int
    scope: Literal["household"] = "household"
    mode: Literal["default", "personalized"]
    label: str
    explicit_preferences: list[str]
    restrictions: list[str]
    targets: list[HealthTarget]
    inferred: list[InferredNeed]
    sources: list[str]
    default_reference: DefaultReference
    missing_fields: list[str] = Field(default_factory=list)
