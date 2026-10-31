"""F05/F08/F11 reservations and pure transition guards, with no persistence or timers."""

from datetime import timedelta
from typing import Literal

from pydantic import AwareDatetime, Field, TypeAdapter, model_validator

from fridge_bridge.business import (
    Amount,
    CandidateSummary,
    ExplicitTrue,
    Ingredient,
    Name,
    NutritionResult,
    SourceRef,
    Version,
)
from fridge_bridge.contracts import DTO, ID, Digest


class Candidate(CandidateSummary):
    active_until: AwareDatetime
    trashed_at: AwareDatetime | None
    purge_at: AwareDatetime | None
    restored_at: AwareDatetime | None

    @model_validator(mode="after")
    def timestamps(self):
        if self.active_until != self.taken_at + timedelta(hours=3):
            raise ValueError("Candidate active window must be three hours")
        if self.state == "active":
            if any(v is not None for v in (self.trashed_at, self.purge_at, self.restored_at)):
                raise ValueError("Active candidate cannot have trash or restore timestamps")
        elif (
            self.trashed_at is None
            or self.trashed_at < self.active_until
            or self.purge_at != self.trashed_at + timedelta(hours=24)
        ):
            raise ValueError("Trash retention is 24 hours from actual trash transition")
        if (self.state == "restored") != (self.restored_at is not None):
            raise ValueError("Restore timestamp and state must agree")
        if self.restored_at is not None and not self.trashed_at <= self.restored_at < self.purge_at:
            raise ValueError("Restore must occur within trash retention")
        return self


class CandidateAction(DTO):
    candidate_id: ID
    expected_version: Version


class CandidateRestored(DTO):
    candidate_id: ID
    version: Version
    leftover_history_id: ID
    inventory_changed: Literal[False] = False
    state: Literal["restored"] = "restored"


def transition_candidate(
    current: Candidate, action: Literal["trash", "restore", "purge"], *, expected_version: int, now
) -> Candidate:
    if current.version != expected_version:
        raise ValueError("CANDIDATE_VERSION_CONFLICT")
    values = current.model_dump()
    if action == "trash" and current.state == "active" and now >= current.active_until:
        values.update(state="trashed", trashed_at=now, purge_at=now + timedelta(hours=24))
    elif action == "restore" and current.state == "trashed" and now < current.purge_at:
        values.update(state="restored", restored_at=now)
    elif action == "purge" and current.state == "trashed" and now >= current.purge_at:
        values.update(state="purged")
    else:
        raise ValueError("CANDIDATE_TRANSITION_INVALID")
    return Candidate.model_validate({**values, "version": current.version + 1})


class LeftoverHistory(DTO):
    leftover_history_id: ID
    candidate_id: ID | None
    source_event_id: ID
    lot_id: ID
    taken_at: AwareDatetime
    food: Ingredient
    notes: Name | None = None
    version: Version
    restored_from_candidate: ID | None = None
    deleted_at: AwareDatetime | None = None


class HistoryCorrection(DTO):
    expected_version: Version
    food: Ingredient
    notes: Name | None


class HistoryDelete(DTO):
    expected_version: Version


class PageQuery(DTO):
    cursor: ID | None = None
    limit: int = Field(default=50, ge=1, le=100, strict=True)
    since: AwareDatetime | None = None
    until: AwareDatetime | None = None

    @model_validator(mode="after")
    def range(self):
        if self.since is not None and self.until is not None and self.since >= self.until:
            raise ValueError("Time range is [since, until)")
        return self


class CandidateList(DTO):
    items: list[Candidate] = Field(max_length=100)
    next_cursor: ID | None


class HistoryList(DTO):
    items: list[LeftoverHistory] = Field(max_length=100)
    next_cursor: ID | None


class HistoryExport(DTO):
    content_type: Literal["text/markdown; charset=utf-8"] = "text/markdown; charset=utf-8"
    filename: str = Field(pattern=r"^[A-Za-z0-9_-]+\.md$", max_length=100)
    content: str = Field(max_length=1000000)


class LabelEvidence(DTO):
    evidence_ref: ID
    event_id: ID
    frame_id: ID
    media_ref: ID
    sha256: Digest
    observed_at: AwareDatetime
    state: Literal["pending_verification"] = "pending_verification"
    raw_text: str | None = Field(default=None, max_length=16000)


class VerifiedNutrition(NutritionResult):
    sources: list[SourceRef] = Field(min_length=1, max_length=100)
    verified_at: AwareDatetime
    estimated: Literal[False] = False


class IntakeConfirmation(DTO):
    source_event_id: ID
    lot_id: ID
    candidate_id: ID | None
    expected_version: Version
    quantity: Amount
    unit: Literal["g", "ml", "serving", "piece"]
    eaten_at: AwareDatetime
    confirmed_by_user: ExplicitTrue

    @model_validator(mode="after")
    def positive_amount(self):
        from decimal import Decimal

        if Decimal(self.quantity) <= 0:
            raise ValueError("Confirmed intake must be positive")
        return self


def kj_to_kcal(value: Amount) -> str:
    from decimal import Decimal

    amount = TypeAdapter(Amount).validate_python(value)
    return format((Decimal(amount) / Decimal("4.184")).quantize(Decimal("0.0001")), "f")
