"""Adapter protocols and the pure-python fallback tracker.

``IouTracker`` is not a toy stub: it is the production fallback when
``supervision`` cannot be installed on the device, and it is what the tests
drive. ``SupervisionTracker`` wraps ByteTrack when the dependency exists.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from .types import Box, Detection, Frame, iou


class FrameSource(Protocol):
    """Yields encoded frames; reconnection and buffering are its own business."""

    def frames(self) -> Iterable[Frame]: ...


class ObjectDetector(Protocol):
    def detect(self, frame: Frame) -> list[Detection]: ...


class Cropper(Protocol):
    """Turns a buffered frame plus a box into encoded bytes."""

    def crop(self, frame: Frame, box: Box, jpeg_quality: int) -> tuple[bytes, int, int]: ...

class Tracker(Protocol):
    def update(self, detections: list[Detection], at: datetime) -> list[Detection]: ...


@dataclass(slots=True)
class _Track:
    track_id: str
    box: Box
    last_seen: datetime
    hits: int = 1
    origin: str = "detector"


@dataclass
class IouTracker:
    """Two-stage association with time-based expiry (deterministic, no numpy).

    Stage 1 is IoU, stage 2 is a centre-distance gate. Stage 2 exists because a
    hand placing something moves a 40x60 box by more than its own height between
    frames at ~7 Hz: IoU alone breaks the track every frame, which silently turns
    a real crossing into "no event".
    """

    iou_threshold: float = 0.3
    max_age_s: float = 1.0
    max_tracks: int = 64
    center_gate_ratio: float = 1.5
    area_ratio_limit: float = 2.0
    _counter: int = field(default=0, init=False, repr=False)
    _tracks: dict[str, _Track] = field(default_factory=dict, init=False, repr=False)
    reused: int = field(default=0, init=False)
    created: int = field(default=0, init=False)

    def update(self, detections: list[Detection], at: datetime) -> list[Detection]:
        # The tracker owns identity: an incoming track_id (e.g. from a previous
        # run or another stage) must never leak through.
        detections = [detection.with_track(None) for detection in detections]
        stale = [
            track_id
            for track_id, track in self._tracks.items()
            if (at - track.last_seen).total_seconds() > self.max_age_s
        ]
        for track_id in stale:
            del self._tracks[track_id]

        ordered = sorted(
            (d for d in detections if d.box.is_valid),
            key=lambda d: d.confidence if d.confidence is not None else 0.0,
            reverse=True,
        )
        free = dict(self._tracks)
        pending: list[Detection] = []
        for detection in ordered:
            best_id: str | None = None
            best_score = self.iou_threshold
            for track_id, track in free.items():
                if (detection.origin == "motion") != (track.origin == "motion"):
                    continue
                candidate = iou(detection.box, track.box)
                if candidate >= best_score:
                    best_id, best_score = track_id, candidate
            if best_id is None:
                pending.append(detection)
                continue
            self._touch(free.pop(best_id), detection.box, at)
            detection = detection.with_track(best_id)
            pending.append(detection)

        # Second stage: match leftovers by centre distance, nearest first.
        assigned: list[Detection] = []
        for detection in pending:
            if detection.track_id is not None:
                assigned.append(detection)
                continue
            compatible = {key: value for key, value in free.items()
                          if (detection.origin == "motion") == (value.origin == "motion")}
            match_id = self._nearest(compatible, detection.box)
            if match_id is not None:
                self._touch(free.pop(match_id), detection.box, at)
                self.reused += 1
                assigned.append(detection.with_track(match_id))
                continue
            if len(self._tracks) >= self.max_tracks:
                continue
            self._counter += 1
            self.created += 1
            new_id = f"trk_{self._counter:06d}"
            self._tracks[new_id] = _Track(new_id, detection.box, at, origin=detection.origin)
            assigned.append(detection.with_track(new_id))
        return assigned

    def _nearest(self, free: dict[str, _Track], box: Box) -> str | None:
        """Stage 2: same object, moved fast.

        Two guards keep this from handing an existing identity to a *different*
        object that happened to appear near the last known position:
          * the area ratio must stay within ``area_ratio_limit``;
          * the gate is relative to the smaller of the two boxes.
        """
        if self.center_gate_ratio <= 0 or not free:
            return None
        cx, cy = box.center
        best_id: str | None = None
        best_key: tuple[float, float] | None = None
        for track_id, track in free.items():
            if not track.box.is_valid or track.box.area <= 0:
                continue
            ratio = box.area / track.box.area
            if not 1.0 / self.area_ratio_limit <= ratio <= self.area_ratio_limit:
                continue
            tx, ty = track.box.center
            distance = ((cx - tx) ** 2 + (cy - ty) ** 2) ** 0.5
            limit = self.center_gate_ratio * min(
                max(box.width, box.height), max(track.box.width, track.box.height)
            )
            if distance > limit:
                continue
            key = (distance, -track.last_seen.timestamp())
            if best_key is None or key < best_key:
                best_id, best_key = track_id, key
        return best_id

    @staticmethod
    def _touch(track: _Track, box: Box, at: datetime) -> None:
        track.box = box
        track.last_seen = at
        track.hits += 1

    def reset(self) -> None:
        self._tracks.clear()


class SupervisionTracker:
    """ByteTrack via ``supervision``; imported lazily so core stays dependency-free."""

    def __init__(self) -> None:
        try:
            import supervision as sv  # type: ignore[import-not-found]
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(
                "supervision 不可用；请 `pip install --no-deps supervision==0.27.0` 或改用 IouTracker"
            ) from exc
        self._sv = sv
        self._tracker = sv.ByteTrack()

    def update(self, detections: list[Detection], at: datetime) -> list[Detection]:
        sv = self._sv
        if not detections:
            self._tracker.update_with_detections(sv.Detections.empty())
            return []
        try:
            import numpy as np  # type: ignore[import-not-found]
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError("ByteTrack 需要 numpy") from exc

        xyxy = np.array([d.box.as_tuple() for d in detections], dtype=float)
        confidence = np.array(
            [d.confidence if d.confidence is not None else 0.0 for d in detections], dtype=float
        )
        class_id = np.array(
            [d.class_id if d.class_id is not None else -1 for d in detections], dtype=int
        )
        tracked = self._tracker.update_with_detections(
            sv.Detections(xyxy=xyxy, confidence=confidence, class_id=class_id)
        )
        return self._map(detections, tracked)

    @staticmethod
    def _map(detections: list[Detection], tracked) -> list[Detection]:
        ids = getattr(tracked, "tracker_id", None)
        result: list[Detection] = []
        for index, xyxy in enumerate(tracked.xyxy):
            box = Box(*(float(value) for value in xyxy))
            best: Detection | None = None
            best_score = 0.0
            for detection in detections:
                candidate = iou(box, detection.box)
                if candidate > best_score:
                    best, best_score = detection, candidate
            if best is None:
                continue
            track_id = None
            if ids is not None and index < len(ids) and ids[index] is not None:
                track_id = f"trk_{int(ids[index]):06d}"
            result.append(best.with_track(track_id))
        return result

    def reset(self) -> None:
        self._tracker.reset()


class PassthroughTracker:
    """Keeps the track id already present on each detection.

    Used by the self-test and by tests that need deterministic identity without
    modelling association quality.
    """

    def update(self, detections: list[Detection], at: datetime) -> list[Detection]:
        return [detection for detection in detections if detection.track_id]

    def reset(self) -> None:
        return None


def make_tracker(kind: str = "iou", **kwargs) -> Tracker:
    if kind == "iou":
        return IouTracker(**kwargs)
    if kind == "bytetrack":
        return SupervisionTracker()
    raise ValueError(f"未知跟踪器: {kind}")
