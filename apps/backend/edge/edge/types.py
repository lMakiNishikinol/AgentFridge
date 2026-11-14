"""Edge-side value types.

Deliberately free of third-party imports: the capture/vision adapters add
numpy/opencv lazily, so every rule in this package stays unit-testable on a
machine that has neither.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal

Zone = Literal["outside", "gate", "inside"]
Direction = Literal["in", "out", "ambiguous"]
ZoneAction = Literal["confirmed", "cancelled", "uncertain"]
MediaType = Literal["image/jpeg", "image/png", "image/webp"]


@dataclass(frozen=True, slots=True)
class Box:
    """Pixel-space xyxy box. x2/y2 are exclusive, matching crop semantics."""

    x1: float
    y1: float
    x2: float
    y2: float

    @property
    def width(self) -> float:
        return self.x2 - self.x1

    @property
    def height(self) -> float:
        return self.y2 - self.y1

    @property
    def area(self) -> float:
        return max(0.0, self.width) * max(0.0, self.height)

    @property
    def center(self) -> tuple[float, float]:
        return ((self.x1 + self.x2) / 2.0, (self.y1 + self.y2) / 2.0)

    @property
    def is_valid(self) -> bool:
        return self.width > 0 and self.height > 0

    def as_tuple(self) -> tuple[float, float, float, float]:
        return (self.x1, self.y1, self.x2, self.y2)

    def as_dict(self) -> dict[str, float]:
        return {"x1": self.x1, "y1": self.y1, "x2": self.x2, "y2": self.y2}

    def pad(self, ratio: float) -> Box:
        if ratio <= 0:
            return self
        dx = self.width * ratio / 2.0
        dy = self.height * ratio / 2.0
        return Box(self.x1 - dx, self.y1 - dy, self.x2 + dx, self.y2 + dy)

    def clamp(self, frame_width: int, frame_height: int) -> Box:
        return Box(
            min(max(self.x1, 0.0), frame_width),
            min(max(self.y1, 0.0), frame_height),
            min(max(self.x2, 0.0), frame_width),
            min(max(self.y2, 0.0), frame_height),
        )

    def ensure_min_side(self, min_side: float, frame_width: int, frame_height: int) -> Box:
        """Grow symmetrically to ``min_side`` then clamp; keep positive size."""
        box = self
        if box.width < min_side:
            grow = (min_side - box.width) / 2.0
            box = Box(box.x1 - grow, box.y1, box.x2 + grow, box.y2)
        if box.height < min_side:
            grow = (min_side - box.height) / 2.0
            box = Box(box.x1, box.y1 - grow, box.x2, box.y2 + grow)
        return box.clamp(frame_width, frame_height)

    def normalized(self, frame_width: int, frame_height: int) -> dict[str, float]:
        """Normalized xyxy against the original frame, clamped to [0, 1]."""
        if frame_width <= 0 or frame_height <= 0:
            raise ValueError("FRAME_SIZE_INVALID")
        values = (
            self.x1 / frame_width,
            self.y1 / frame_height,
            self.x2 / frame_width,
            self.y2 / frame_height,
        )
        return dict(zip(("x1", "y1", "x2", "y2"), (min(max(v, 0.0), 1.0) for v in values)))


def iou(left: Box, right: Box) -> float:
    ix1 = max(left.x1, right.x1)
    iy1 = max(left.y1, right.y1)
    ix2 = min(left.x2, right.x2)
    iy2 = min(left.y2, right.y2)
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    if inter <= 0.0:
        return 0.0
    union = left.area + right.area - inter
    return inter / union if union > 0 else 0.0


def intersection_ratio(inner: Box, outer: Box) -> float:
    """Fraction of ``inner`` covered by ``outer`` (0..1)."""
    if inner.area <= 0:
        return 0.0
    ix1 = max(inner.x1, outer.x1)
    iy1 = max(inner.y1, outer.y1)
    ix2 = min(inner.x2, outer.x2)
    iy2 = min(inner.y2, outer.y2)
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    return min(inter / inner.area, 1.0)


@dataclass(frozen=True, slots=True)
class Detection:
    """One detector output. Labels are evidence, never food identity."""

    box: Box
    confidence: float | None = None
    class_id: int | None = None
    label: str | None = None
    track_id: str | None = None
    origin: str = "detector"

    def with_track(self, track_id: str | None) -> Detection:
        return replace(self, track_id=track_id)


@dataclass(frozen=True, slots=True)
class Frame:
    """An encoded source frame plus whatever detections are known for it."""

    frame_id: str
    captured_at: datetime
    width: int
    height: int
    image: bytes
    media_type: MediaType = "image/jpeg"
    detections: tuple[Detection, ...] = ()

    @property
    def byte_size(self) -> int:
        return len(self.image)

    def with_detections(self, detections: tuple[Detection, ...]) -> Frame:
        return replace(self, detections=detections)


@dataclass(frozen=True, slots=True)
class FrameQuality:
    """Selection metrics for one frame of one candidate track (all normalized)."""

    frame_id: str
    captured_at: datetime
    box: Box
    area_norm: float
    sharpness: float = 0.0
    margin_norm: float = 0.0
    overlap_norm: float = 0.0


@dataclass(frozen=True, slots=True)
class Observation:
    """One zone observation of one track at one instant.

    Only real observations may be fed in; track predictions must not be used as
    zone evidence (contract: no fabricated direction without a stable track).
    """

    track_id: str
    zone: Zone
    box: Box
    captured_at: datetime
    motion_observed: bool = True
    detection: Detection | None = None
