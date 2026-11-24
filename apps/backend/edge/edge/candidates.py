"""Turn motion boxes into candidate detections.

The requirement is explicit: a moving object that the detector cannot name must
still be kept as a candidate. Two failure modes are guarded here:

  * a person (or a lone arm) must never become a candidate — the requirement says
    "人物、空手或仅手臂的动作不能判为物体进出";
  * one physical object must not exist twice (a YOLO track *and* a motion track),
    which would publish the same crossing twice.

Overlap is therefore tested with containment ratios as well as IoU: a deflated or
dilated MOG2 blob rarely has IoU > 0.3 with the detection box, but it is almost
always contained by it.
"""

from __future__ import annotations

from dataclasses import dataclass

from .types import Box, Detection, intersection_ratio, iou

DEFAULT_OVERLAP_THRESHOLD = 0.3
DEFAULT_CONTAINMENT_THRESHOLD = 0.5
DEFAULT_MAX_ASPECT = 6.0


@dataclass(frozen=True, slots=True)
class MotionCandidates:
    """Synthesize ``origin="motion"`` detections for unexplained motion."""

    min_area_norm: float = 0.0
    overlap_threshold: float = DEFAULT_OVERLAP_THRESHOLD
    containment_threshold: float = DEFAULT_CONTAINMENT_THRESHOLD
    max_aspect: float = DEFAULT_MAX_ASPECT
    person_containment_threshold: float = 0.4

    def synthesize(
        self,
        motion_boxes: tuple[Box, ...],
        detected: tuple[Detection, ...],
        *,
        frame_area: float,
        persons: tuple[Box, ...] = (),
    ) -> list[Detection]:
        if frame_area <= 0:
            return []
        synth: list[Detection] = []
        for box in motion_boxes:
            if not box.is_valid:
                continue
            if box.area / frame_area < self.min_area_norm:
                continue
            if _looks_like_a_limb(box, self.max_aspect):
                continue
            if any(_covered_by(box, person, self.person_containment_threshold) for person in persons):
                # Person, hand or forearm: never an object event.
                continue
            if any(self._same_object(box, detection.box) for detection in detected):
                continue
            synth.append(Detection(box=box, origin="motion"))
        return synth

    def _same_object(self, motion: Box, detection: Box) -> bool:
        if iou(motion, detection) >= self.overlap_threshold:
            return True
        # A huge scene/background detection can contain a separate small
        # moving object without being the same object.
        if (
            detection.area <= 3 * motion.area
            and intersection_ratio(motion, detection) >= self.containment_threshold
        ):
            return True
        return intersection_ratio(detection, motion) >= self.containment_threshold


def _covered_by(box: Box, other: Box, threshold: float) -> bool:
    return (
        intersection_ratio(box, other) >= threshold
        or intersection_ratio(other, box) >= threshold
    )


def _looks_like_a_limb(box: Box, max_aspect: float) -> bool:
    """A long thin blob is a forearm/edge artefact, not a carried object."""
    if box.width <= 0 or box.height <= 0:
        return True
    return max(box.width / box.height, box.height / box.width) > max_aspect


def person_coverage(box: Box, persons: tuple[Box, ...]) -> float:
    """Largest containment ratio between a motion blob and any person box."""
    best = 0.0
    for person in persons:
        best = max(best, intersection_ratio(box, person), intersection_ratio(person, box))
    return min(best, 1.0)


def explain_motion(
    detection: Detection,
    motion_boxes: tuple[Box, ...],
    *,
    overlap_threshold: float = 0.1,
    containment_threshold: float = DEFAULT_CONTAINMENT_THRESHOLD,
) -> bool:
    """True when this detection is backed by motion evidence in this frame."""
    if detection.origin == "motion":
        return True
    # A held object can occupy only a small part of an arm-sized foreground
    # component. IoU alone incorrectly removes its actual motion evidence.
    return any(
        iou(detection.box, motion) >= overlap_threshold
        or intersection_ratio(detection.box, motion) >= containment_threshold
        for motion in motion_boxes
    )
