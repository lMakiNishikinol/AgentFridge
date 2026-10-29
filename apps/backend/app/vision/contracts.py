from decimal import Decimal
from typing import Annotated, Literal

from fridge_bridge.business import Amount
from fridge_bridge.contracts import DTO
from fridge_bridge.lifecycle import LabelEvidence
from pydantic import AwareDatetime, Field, StringConstraints, model_validator

from app.devices.contracts import Digest, FoodEvent, Identifier, validate_event_write


class RecognitionImage(DTO):
    """Trusted private media reference; signed cloud URL is resolved only by a future adapter."""

    frame_id: Identifier
    media_ref: Identifier
    sha256: Digest


class VisionRequest(DTO):
    request_id: str = Field(min_length=1, max_length=128)
    task_id: Identifier
    event_id: Identifier
    observed_event_version: int = Field(ge=0, strict=True)
    inference_run_id: Identifier
    images: list[RecognitionImage] = Field(min_length=1, max_length=3)

    @model_validator(mode="after")
    def unique_frames(self):
        if len({image.frame_id for image in self.images}) != len(self.images):
            raise ValueError("Recognition frame IDs must be unique")
        return self


class RecognizedFood(DTO):
    name: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
        | None
    ) = None
    category: Literal["fresh", "leftover", "snack", "unknown"]
    quantity: Amount | None = None
    unit: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)] | None
    ) = None
    evidence_frame_ids: list[Identifier] = Field(min_length=1, max_length=3)
    information_gaps: list[str] = Field(default_factory=list, max_length=30)
    label_evidence: list[LabelEvidence] = Field(default_factory=list, max_length=3)

    @model_validator(mode="after")
    def amount_has_unit(self):
        if self.quantity is not None and Decimal(self.quantity) <= 0:
            raise ValueError("A known food quantity must be positive")
        if self.quantity is not None and self.unit is None:
            raise ValueError("A known quantity requires an explicit unit")
        return self


class VisionObservation(DTO):
    event_id: Identifier
    observed_event_version: int = Field(ge=0, strict=True)
    inference_run_id: Identifier
    state: Literal["identified", "needs_input", "no_food_evidence"]
    items: list[RecognizedFood] = Field(default_factory=list, max_length=100)
    missing_fields: list[str] = Field(default_factory=list, max_length=30)
    provider_ref: str = Field(min_length=1, max_length=128)
    provider_version: str = Field(min_length=1, max_length=128)
    completed_at: AwareDatetime

    @model_validator(mode="after")
    def no_fake_identification(self):
        if self.state == "identified" and (not self.items or any(not i.name for i in self.items)):
            raise ValueError("Identified observations require named items")
        if self.state == "no_food_evidence" and self.items:
            raise ValueError("No-food evidence cannot contain identified food items")
        return self


def validate_observation(
    request: VisionRequest, observation: VisionObservation
) -> VisionObservation:
    """Validate correlation only; the future writer must also check current DB version/state."""
    identity = (request.event_id, request.observed_event_version, request.inference_run_id)
    actual = (
        observation.event_id,
        observation.observed_event_version,
        observation.inference_run_id,
    )
    if actual != identity:
        raise ValueError("Recognition result does not belong to the requested observation")
    allowed = {image.frame_id for image in request.images}
    if any(set(item.evidence_frame_ids) - allowed for item in observation.items):
        raise ValueError("Recognition evidence must refer to a requested frame")
    images = {image.frame_id: image for image in request.images}
    for item in observation.items:
        for evidence in item.label_evidence:
            image = images.get(evidence.frame_id)
            if (
                image is None
                or evidence.event_id != request.event_id
                or evidence.frame_id not in item.evidence_frame_ids
                or evidence.media_ref != image.media_ref
                or evidence.sha256 != image.sha256
            ):
                raise ValueError("Label evidence must bind the original event and image")
    return observation


def validate_observation_write(
    current: FoodEvent, request: VisionRequest, observation: VisionObservation
):
    validate_observation(request, observation)
    if current.event_id != request.event_id or current.inference_run_id != request.inference_run_id:
        raise ValueError("INFERENCE_RUN_CONFLICT")
    validate_event_write(current, expected_version=request.observed_event_version)
