"""Transport-neutral edge event DTOs. Detector labels are evidence, never food identity."""

from typing import Literal

from pydantic import AwareDatetime, Field, model_validator

from fridge_bridge.business import Ingredient, Name, Version
from fridge_bridge.contracts import DTO, Digest
from fridge_bridge.contracts import ID as Identifier

Zone = Literal["outside", "gate", "inside"]


class NormalizedBox(DTO):
    """xyxy normalized against the unletterboxed original frame, not the inference tensor."""

    x1: float = Field(ge=0, le=1, allow_inf_nan=False)
    y1: float = Field(ge=0, le=1, allow_inf_nan=False)
    x2: float = Field(ge=0, le=1, allow_inf_nan=False)
    y2: float = Field(ge=0, le=1, allow_inf_nan=False)

    @model_validator(mode="after")
    def ordered(self):
        if self.x1 >= self.x2 or self.y1 >= self.y2:
            raise ValueError("A box must have positive width and height")
        return self


class DetectionEvidence(DTO):
    box: NormalizedBox
    class_id: int | None = Field(default=None, ge=0, strict=True)
    detector_label: str | None = Field(default=None, max_length=100)
    confidence: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    track_id: Identifier | None = None


class FrameManifest(DTO):
    frame_id: Identifier
    captured_at: AwareDatetime
    width: int = Field(gt=0, le=16384, strict=True)
    height: int = Field(gt=0, le=16384, strict=True)
    media_type: Literal["image/jpeg", "image/png", "image/webp"]
    byte_size: int = Field(gt=0, le=5 * 1024 * 1024, strict=True)
    sha256: Digest
    detections: list[DetectionEvidence] = Field(default_factory=list, max_length=100)


class MotionEvidence(DTO):
    motion_observed: bool = Field(strict=True)
    zones: list[Zone] = Field(default_factory=list, max_length=64)
    detector_version: str | None = Field(default=None, max_length=100)
    tracker_version: str | None = Field(default=None, max_length=100)


class EdgeEventMetadata(DTO):
    """Reserved W04 metadata for one object and its single initial cropped image."""

    contract_version: Literal["vision-reservation-0.1"] = "vision-reservation-0.1"
    event_id: Identifier
    occurred_at: AwareDatetime
    direction: Literal["in", "out", "ambiguous"]
    direction_state: Literal["confirmed", "ambiguous"]
    evidence: MotionEvidence
    frames: list[FrameManifest] = Field(min_length=1, max_length=1)

    @model_validator(mode="after")
    def consistent(self):
        if (self.direction == "ambiguous") != (self.direction_state == "ambiguous"):
            raise ValueError("Ambiguous direction and state must agree")
        return self


class DeviceBinding(DTO):
    """Created only by a future trusted device authenticator, never from event JSON."""

    device_id: Identifier
    household_id: Identifier


class EventAccepted(DTO):
    event_id: Identifier
    event_version: int = Field(ge=0, strict=True)
    task_id: Identifier
    state: Literal["queued"]


class EventQuestion(DTO):
    field: Name
    question: Name
    choices: list[Name] = Field(default_factory=list, max_length=20)


class EventImage(DTO):
    frame_id: Identifier
    media_ref: Identifier
    sha256: Digest


class EventError(DTO):
    """Public device failure; raw provider diagnostics are never returned here."""

    code: Name
    message: Name


class FoodEvent(DTO):
    event_id: Identifier
    event_version: Version
    state: Literal[
        "queued", "recognizing", "waiting_user", "failed", "resolved", "rejected"
    ]
    direction: Literal["in", "out", "ambiguous"]
    questions: list[EventQuestion] = Field(max_length=30)
    items: list[Ingredient] = Field(max_length=100)
    inference_run_id: Identifier | None
    resolution_source: Literal["vision", "manual"] | None
    images: list[EventImage] = Field(default_factory=list, max_length=3)
    task_id: Identifier | None = None
    task_state: (
        Literal["queued", "running", "waiting_user", "retryable", "succeeded", "failed"]
        | None
    ) = None
    error: EventError | None = None


class EventResolution(DTO):
    expected_event_version: Version
    direction: Literal["in", "out"]
    items: list[Ingredient] = Field(min_length=1, max_length=100)


class ReshootMetadata(DTO):
    event_id: Identifier
    expected_event_version: Version
    frames: list[FrameManifest] = Field(min_length=1, max_length=3)

    @model_validator(mode="after")
    def unique_frames(self):
        if len({f.frame_id for f in self.frames}) != len(self.frames):
            raise ValueError("Frame IDs must be unique")
        return self


def validate_event_write(current: FoodEvent, *, expected_version: int, allow_failed: bool = False):
    if current.event_version != expected_version:
        raise ValueError("EVENT_VERSION_CONFLICT")
    if current.state == "failed" and not allow_failed:
        raise ValueError("EVENT_PROCESSING_FAILED")
    allowed = {"queued", "recognizing", "waiting_user"}
    if allow_failed:
        allowed.add("failed")
    if current.state not in allowed:
        raise ValueError("EVENT_ALREADY_RESOLVED")


def validate_reshoot(current: FoodEvent, metadata: ReshootMetadata):
    if current.event_id != metadata.event_id:
        raise ValueError("EVENT_ID_MISMATCH")
    validate_event_write(current, expected_version=metadata.expected_event_version, allow_failed=True)
