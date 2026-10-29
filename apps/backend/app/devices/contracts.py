"""Transport-neutral edge event DTOs. Detector labels are evidence, never food identity."""

from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, StringConstraints, model_validator

from app.core.protocol import DTO

Identifier = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.:-]{1,64}$")]
Digest = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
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
    """Reserved W04 multipart metadata; files are separate and receiver-side verified."""

    contract_version: Literal["vision-reservation-0.1"] = "vision-reservation-0.1"
    event_id: Identifier
    occurred_at: AwareDatetime
    direction: Literal["in", "out", "ambiguous"]
    direction_state: Literal["confirmed", "ambiguous"]
    evidence: MotionEvidence
    frames: list[FrameManifest] = Field(min_length=1, max_length=3)

    @model_validator(mode="after")
    def consistent(self):
        if (self.direction == "ambiguous") != (self.direction_state == "ambiguous"):
            raise ValueError("Ambiguous direction and state must agree")
        if len({frame.frame_id for frame in self.frames}) != len(self.frames):
            raise ValueError("Frame IDs must be unique within an event")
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
