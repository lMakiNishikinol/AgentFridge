"""Short optical-flow continuation of real detector boxes, never a prediction.

Each continuation requires foreground feature correspondences, a forward/backward
check and a consistent affine transform. No new object can originate here.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .imaging import decode, require_cv2, require_numpy
from .types import Box, Detection, Frame, iou


@dataclass
class _Anchor:
    detection: Detection
    points: object
    seeded_at: datetime
    corners: object


class SparseObjectFlow:
    def __init__(
        self, *, max_seed_age_s: float = 3.0, person_class_ids: tuple[int, ...] = (0,)
    ) -> None:
        self._cv2 = require_cv2()
        self._np = require_numpy()
        self._previous = None
        self._anchors: list[_Anchor] = []
        self._last_at = None
        self._max_seed_age = max_seed_age_s
        self._persons = person_class_ids

    def update(self, frame: Frame, detections: list[Detection]) -> list[Detection]:
        cv2, np = self._cv2, self._np
        if not self._anchors and not any(item.class_id not in self._persons for item in detections):
            self._previous = None
            self._last_at = frame.captured_at
            return list(detections)
        gray = cv2.cvtColor(decode(cv2, frame.image), cv2.COLOR_BGR2GRAY)
        # Use a consistent half-resolution coordinate space, independent of
        # input resolution. Normalisation protects LK from global exposure ramps.
        scale = min(1.0, 480 / frame.width)
        gray = cv2.resize(gray, None, fx=scale, fy=scale)
        median = float(np.median(gray))
        gray = cv2.convertScaleAbs(gray, alpha=min(3.0, 128 / max(1, median)))
        propagated = []
        gap = (frame.captured_at - self._last_at).total_seconds() if self._last_at else 0
        if self._previous is not None and self._previous.shape == gray.shape and 0 < gap <= 0.5:
            for anchor in self._anchors:
                age = (frame.captured_at - anchor.seeded_at).total_seconds()
                if age > self._max_seed_age:
                    continue
                continued = self._continue(anchor, gray, scale, frame)
                if continued is not None:
                    propagated.append(continued)
        anchors = []
        result = list(detections)
        for detection in detections:
            if detection.class_id in self._persons or not detection.box.is_valid:
                continue
            points = self._features(gray, detection.box, scale)
            if points is not None and len(points) >= 6:
                box = detection.box
                corners = np.float32(
                    [[[box.x1, box.y1], [box.x2, box.y1], [box.x2, box.y2], [box.x1, box.y2]]]
                )
                anchors.append(_Anchor(detection, points, frame.captured_at, corners))
        for anchor in propagated:
            if any(
                iou(anchor.detection.box, item.box) >= 0.2
                for item in detections
                if item.class_id not in self._persons
            ):
                continue
            anchors.append(anchor)
            result.append(anchor.detection)
        self._anchors = anchors[:64]
        self._previous = gray
        self._last_at = frame.captured_at
        return result

    def _features(self, gray, box: Box, scale: float):
        cv2, np = self._cv2, self._np
        mask = np.zeros_like(gray)
        # Stay away from the background around a detector box.
        dx, dy = box.width * 0.18, box.height * 0.18
        x0, y0, x1, y1 = (
            int(v * scale) for v in (box.x1 + dx, box.y1 + dy, box.x2 - dx, box.y2 - dy)
        )
        mask[max(0, y0) : max(0, y1), max(0, x0) : max(0, x1)] = 255
        return cv2.goodFeaturesToTrack(
            gray, maxCorners=48, qualityLevel=0.02, minDistance=3, mask=mask, blockSize=3
        )

    def _continue(self, anchor, gray, scale, frame):
        cv2, np = self._cv2, self._np
        old = anchor.points
        new, status, _ = cv2.calcOpticalFlowPyrLK(
            self._previous, gray, old, None, winSize=(21, 21), maxLevel=3
        )
        if new is None:
            return None
        back, reverse, _ = cv2.calcOpticalFlowPyrLK(
            gray, self._previous, new, None, winSize=(21, 21), maxLevel=3
        )
        if back is None:
            return None
        valid = (
            (status.ravel() == 1)
            & (reverse.ravel() == 1)
            & (np.linalg.norm(old - back, axis=2).ravel() < 1.2)
        )
        if valid.sum() < 6 or valid.mean() < 0.6:
            return None
        matrix, inliers = cv2.estimateAffinePartial2D(
            old[valid], new[valid], method=cv2.RANSAC, ransacReprojThreshold=1.5
        )
        if matrix is None or inliers.mean() < 0.65:
            return None
        factor = float(np.linalg.norm(matrix[:, 0]))
        if not 0.85 <= factor <= 1.18:
            return None
        box = anchor.detection.box
        # Transform the polygon, not last frame's axis-aligned bounding box.
        # Repeated AABB rotation otherwise expands a stationary rotating item.
        corners = cv2.transform(anchor.corners * scale, matrix) / scale
        mapped = corners[0]
        updated = Box(
            float(mapped[:, 0].min()),
            float(mapped[:, 1].min()),
            float(mapped[:, 0].max()),
            float(mapped[:, 1].max()),
        ).clamp(frame.width, frame.height)
        if not updated.is_valid or updated.area < 0.5 * box.area:
            return None
        from dataclasses import replace

        detection = replace(anchor.detection, box=updated, origin="flow")
        points = new[valid][inliers.ravel().astype(bool)]
        return _Anchor(detection, points, anchor.seeded_at, corners)
