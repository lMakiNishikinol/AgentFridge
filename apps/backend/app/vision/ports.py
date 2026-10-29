from typing import Protocol

from app.core.errors import AppError
from app.vision.contracts import VisionObservation, VisionRequest


class VisionModelPort(Protocol):
    async def recognize(self, request: VisionRequest) -> VisionObservation:
        """Future R01 adapter. Recognition is advisory; it must never write inventory."""
        ...


class DisabledVisionModel:
    async def recognize(self, request: VisionRequest) -> VisionObservation:
        raise AppError(503, "UPSTREAM_UNAVAILABLE", "识图模型仅预留接口，尚未接入")
