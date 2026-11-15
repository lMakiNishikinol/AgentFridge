"""Shared fixtures/helpers for the edge test-suite."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from edge.contract import EventMaterial
from edge.synthetic import make_noisy_png, make_png
from edge.types import Box, Detection, Frame

BASE = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def at(seconds: float) -> datetime:
    return BASE + timedelta(seconds=seconds)


def event_material(**overrides) -> EventMaterial:
    """A complete two-frame packet material (crop + origin, both real PNG)."""
    data = dict(
        event_id="evt_20260101T120000_abcd1234",
        occurred_at=BASE,
        direction="in",
        direction_state="confirmed",
        zones=("outside", "gate", "inside"),
        motion_observed=True,
        detector_version="yolov8n-416-onnx",
        tracker_version="iou-v1",
        crop_frame_id="f_0001_crop",
        crop_captured_at=BASE,
        crop_width=40,
        crop_height=60,
        crop=make_png(40, 60),
        origin_frame_id="f_0001",
        origin_captured_at=BASE,
        origin_width=320,
        origin_height=180,
        origin=make_png(320, 180),
        detections=(
            {
                "box": {"x1": 0.4, "y1": 0.3, "x2": 0.6, "y2": 0.8},
                "class_id": 39,
                "detector_label": "bottle",
                "confidence": 0.8,
                "track_id": "trk_1",
            },
        ),
        media_type="image/png",
    )
    data.update(overrides)
    return EventMaterial(**data)


def detection(
    *,
    center_y: float = 90.0,
    center_x: float = 160.0,
    track_id: str | None = "trk_1",
    class_id: int | None = 39,
    confidence: float | None = 0.8,
    width: float = 40.0,
    height: float = 60.0,
    label: str | None = "bottle",
) -> Detection:
    return Detection(
        box=Box(center_x - width / 2, center_y - height / 2, center_x + width / 2, center_y + height / 2),
        confidence=confidence,
        class_id=class_id,
        label=label,
        track_id=track_id,
    )


def frame(
    index: int,
    *,
    center_y: float = 90.0,
    track_id: str | None = "trk_1",
    class_id: int | None = 39,
    width: int = 320,
    height: int = 180,
    detections: tuple[Detection, ...] | None = None,
) -> Frame:
    image = make_png(width, height)
    if detections is None:
        detections = (detection(center_y=center_y, track_id=track_id, class_id=class_id),)
    return Frame(
        frame_id=f"f_{index:04d}",
        captured_at=at(index),
        width=width,
        height=height,
        image=image,
        media_type="image/png",
        detections=tuple(detections),
    )


def crossing_frames(centers: tuple[float, ...], *, track_id: str = "trk_1") -> list[Frame]:
    return [frame(index, center_y=center_y, track_id=track_id) for index, center_y in enumerate(centers)]


class NoisyCropper:
    """Crop bytes are incompressible, so real byte budgets can be exercised."""

    media_type = "image/png"

    def crop(self, frame, box, jpeg_quality: int) -> tuple[bytes, int, int]:
        width = max(1, int(round(box.width)))
        height = max(1, int(round(box.height)))
        return make_noisy_png(width, height), width, height

    def origin(self, frame) -> tuple[bytes, int, int]:
        return frame.image, frame.width, frame.height


class SingleTrackTracker:
    """Assign one stable id to everything (motion-only runs have no detector ids)."""

    def __init__(self, track_id: str = "trk_1") -> None:
        self.track_id = track_id

    def update(self, detections, at):
        return [item.with_track(self.track_id) for item in detections if item.box.is_valid]

    def reset(self) -> None:
        return None
