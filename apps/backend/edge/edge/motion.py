"""Motion gating: decides when the detector is allowed to spend CPU.

Two layers:
  * ``MotionGate`` — pure hysteresis + coast logic, testable everywhere;
  * ``Mog2Motion`` — the opencv implementation that produces motion boxes,
    imported lazily and skipped entirely when motion detection is unavailable.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from .imaging import decode, require_numpy
from .types import Box, Frame


@dataclass
class MotionGate:
    """Trigger on any qualifying motion, stay active for ``coast_s``."""

    min_area_norm: float = 0.004
    coast_s: float = 0.6
    _last_motion_at: datetime | None = field(default=None, init=False, repr=False)

    def observe(self, boxes: list[Box], frame_area: float, at: datetime) -> bool:
        if frame_area <= 0:
            return self.active(at)
        triggered = any(box.is_valid and (box.area / frame_area) >= self.min_area_norm for box in boxes)
        if triggered:
            self._last_motion_at = at
        return self.active(at)

    def active(self, at: datetime) -> bool:
        if self._last_motion_at is None:
            return False
        return (at - self._last_motion_at).total_seconds() <= self.coast_s

    def reset(self) -> None:
        self._last_motion_at = None


class Mog2Motion:
    """MOG2 background subtraction on a downscaled grayscale thumbnail.

    Components above 65% of the frame are rejected as global illumination
    changes. This fixed guard is not the configurable minimum motion area;
    changing it requires replay validation against the original video corpus.
    """

    def __init__(self, *, thumb_width: int = 480, thumb_height: int = 270, history: int = 200,
                 var_threshold: float = 24.0, min_area_norm: float = 0.004) -> None:
        try:
            import cv2  # type: ignore[import-not-found]
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError("运动检测需要 opencv（Termux: pkg install opencv）") from exc
        self._cv2 = cv2
        self._thumb = (thumb_width, thumb_height)
        self._min_area_norm = min_area_norm
        self._bg = cv2.createBackgroundSubtractorMOG2(
            history=history, varThreshold=var_threshold, detectShadows=False
        )
        self._kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))

    def boxes(self, frame: Frame) -> list[Box]:
        cv2 = self._cv2
        array = decode(cv2, frame.image)
        thumb = cv2.resize(array, self._thumb, interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(thumb, cv2.COLOR_BGR2GRAY)
        # Camera auto-exposure changes every pixel together. Compensate that
        # global gain before background subtraction so it does not turn the
        # entire doorway (and a held item inside it) into one giant component.
        median = float(require_numpy().median(gray))
        gray = cv2.convertScaleAbs(gray, alpha=min(3.0, 128 / max(1.0, median)))
        mask = self._bg.apply(gray)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, self._kernel)
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        scale_x = frame.width / self._thumb[0]
        scale_y = frame.height / self._thumb[1]
        area = float(frame.width * frame.height)
        boxes: list[Box] = []
        for contour in contours:
            x, y, w, h = cv2.boundingRect(contour)
            box = Box(x * scale_x, y * scale_y, (x + w) * scale_x, (y + h) * scale_y)
            if self._min_area_norm <= box.area / area <= .65:
                boxes.append(box)
        return boxes
