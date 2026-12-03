"""Pipeline orchestration: frames -> tracking -> zones -> crop -> packet.

Every expensive step is injected (detector, tracker, cropper, publisher), so this
module is the place where the contract rules live and the only place that needs
to be understood to reason about "how many events does one action produce".
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .candidates import MotionCandidates, explain_motion, person_coverage
from .config import Config
from .contract import ID_PATTERN, EventMaterial
from .geometry import crop_box, crop_pixels, margin_norm, zone_of
from .publish import Publisher, QueueFull
from .ring import FrameRing
from .select import SelectWeights, choose, sharpness_score
from .tracker import Cropper, Tracker
from .types import Box, Detection, Frame, FrameQuality, Observation, iou
from .zones import Decision, ZoneStateMachine

MIN_PUBLISH_AREA_NORM = 0.0015
QUALITY_HISTORY = 64


@dataclass(frozen=True, slots=True)
class StepOutcome:
    decision: Decision
    path: Path | None = None
    error: str | None = None
    contract_mode: str | None = None

    @property
    def published(self) -> bool:
        return self.path is not None


@dataclass
class Pipeline:
    config: Config
    tracker: Tracker
    cropper: Cropper
    publisher: Publisher
    detector_version: str = ""
    tracker_version: str = ""
    logger: Any = None
    media_type: str = "image/jpeg"
    machine: ZoneStateMachine | None = None
    weights: SelectWeights | None = None
    ring: FrameRing | None = None
    candidates: MotionCandidates | None = None
    min_publish_area_norm: float = MIN_PUBLISH_AREA_NORM
    _qualities: dict[str, list[FrameQuality]] = field(default_factory=dict, init=False, repr=False)
    _motion_evidence: dict[str, bool] = field(default_factory=dict, init=False, repr=False)
    _merged_notes: list[dict[str, Any]] = field(default_factory=list, init=False, repr=False)
    _last_person_note: datetime | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        self.machine = self.machine or ZoneStateMachine(self.config.zone)
        self.ring = self.ring or FrameRing(
            max_frames=self.config.publish.ring_max_frames,
            max_bytes=self.config.publish.ring_max_bytes,
        )
        self.weights = self.weights or SelectWeights(
            area=self.config.select.w_area,
            sharpness=self.config.select.w_sharpness,
            margin=self.config.select.w_margin,
            overlap=self.config.select.w_overlap,
        )
        self.candidates = self.candidates or MotionCandidates(
            min_area_norm=self.config.analysis.motion_min_area_norm,
            person_containment_threshold=self.config.analysis.person_containment_threshold,
        )

    # -- main step -------------------------------------------------------
    def step(
        self,
        frame: Frame,
        *,
        sharpness: float = 0.0,
        at: datetime | None = None,
        motion_boxes: tuple[Box, ...] = (),
        motion_supported: bool = False,
        degraded: str | None = None,
    ) -> list[StepOutcome]:
        moment = at or frame.captured_at
        person_ids = set(self.config.detector.person_class_ids)
        items = [d for d in frame.detections if d.class_id not in person_ids]
        persons = [d.box for d in frame.detections if d.class_id in person_ids]
        area_total = float(frame.width * frame.height)

        # One physical object must not be tracked twice. The detector runs NMS per
        # class, so the same bottle can arrive as both "bottle" and "cup"; merging
        # here is what keeps "one crossing -> one event" true. Same-class boxes
        # merge at the configured IoU, different classes only when they almost
        # coincide (a container next to the item it holds is two objects).
        merged, notes = _merge_overlaps(items, self.config.detector.iou)
        self._merged_notes = notes
        synthesized = (
            self.candidates.synthesize(
                motion_boxes,
                tuple(merged),
                frame_area=area_total,
                persons=tuple(persons),
            )
            if motion_supported and self.candidates is not None
            else []
        )
        if motion_supported and persons and motion_boxes:
            hidden = [
                box
                for box in motion_boxes
                if box.is_valid
                and person_coverage(box, tuple(persons))
                >= self.config.analysis.person_containment_threshold
            ]
            if hidden:
                self._note_person_motion(hidden, persons, moment)
        tracked = self.tracker.update([*merged, *synthesized], moment)
        self.ring.push(frame.with_detections(tuple(tracked)))

        sharp = sharpness_score(sharpness, self.config.analysis.sharpness_scale) if sharpness else 0.0
        outcomes: list[StepOutcome] = []
        for detection in tracked:
            if not detection.track_id or not detection.box.is_valid:
                continue
            moving = (
                explain_motion(detection, motion_boxes,
                               containment_threshold=self.candidates.containment_threshold)
                if motion_supported else True
            )
            if not moving:
                # Tracker continuity is useful, but a stationary detection
                # cannot seed evidence for a later crossing.
                continue
            state = self.machine.state_of(detection.track_id)
            if (
                state is not None and state.last_seen is not None
                and (moment - state.last_seen).total_seconds() > self.config.zone.max_gap_s
            ):
                self._forget(detection.track_id)
            center_x, center_y = detection.box.center
            zone = zone_of(
                center_y / frame.height,
                gate_top_norm=self.config.zone.gate_top_norm,
                gate_bottom_norm=self.config.zone.gate_bottom_norm,
                invert=self.config.zone.invert,
            )
            if zone == "gate" and state is None and detection.origin == "detector":
                self._handoff_motion_origin(detection, motion_boxes, tracked, moment)
            quality = FrameQuality(
                frame_id=frame.frame_id,
                captured_at=moment,
                box=detection.box,
                area_norm=detection.box.area / area_total if area_total else 0.0,
                sharpness=sharp,
                margin_norm=margin_norm(detection.box, frame.width, frame.height),
                overlap_norm=max(
                    (self._overlap(detection.box, person) for person in persons), default=0.0
                ),
            )
            history = self._qualities.setdefault(detection.track_id, [])
            history.append(quality)
            if len(history) > QUALITY_HISTORY:
                del history[: len(history) - QUALITY_HISTORY]
            if motion_supported and moving:
                self._motion_evidence[detection.track_id] = True
            decision = self.machine.observe(
                Observation(
                    track_id=detection.track_id,
                    zone=zone,
                    box=detection.box,
                    captured_at=moment,
                    motion_observed=moving,
                    detection=detection,
                )
            )
            if decision is None:
                continue
            if decision.confirmed:
                try:
                    outcomes.append(self._publish(decision, degraded=degraded))
                finally:
                    self._forget(decision.track_id)
            else:
                # Rejected crossings must be traceable: "no events today" has to
                # be explainable from the log, not from guesswork.
                self._log(
                    "info",
                    "crossing_rejected",
                    track_id=decision.track_id,
                    reason=decision.reason,
                    zones=list(decision.zones_path),
                )
                outcomes.append(StepOutcome(decision, error=f"not_published:{decision.reason}"))
                # The cancellation frame still belongs to the rejected attempt.
                # Reusing it can lend strong evidence to a later weak crossing.
                self._qualities[detection.track_id] = []
        return outcomes

    def _handoff_motion_origin(
        self, detection: Detection, motion_boxes: tuple[Box, ...],
        tracked: list[Detection], moment: datetime,
    ) -> None:
        # The raw foreground must independently agree with the newly seen
        # object. Do not join arm-sized blobs or compete for another track.
        matching = [box for box in motion_boxes if iou(box, detection.box) >= 0.65]
        if len(matching) != 1:
            return
        box, = matching
        if sum(iou(item.box, box) >= 0.65 for item in tracked if item.origin != "motion") != 1:
            return
        active_ids = {item.track_id for item in tracked}
        previous_ids = []
        for track_id, history in self._qualities.items():
            if not history:
                # A cancellation clears the record: no earlier frame is left to
                # lend a motion origin from.
                continue
            latest = history[-1]
            gap = (moment - latest.captured_at).total_seconds()
            if track_id in active_ids or not 0 < gap <= min(0.25, self.config.zone.max_gap_s):
                continue
            if iou(latest.box, box) < 0.65:
                continue
            buffered = self.ring.get(latest.frame_id)
            if buffered is not None and any(
                item.track_id == track_id and item.origin == "motion"
                for item in buffered.detections
            ):
                previous_ids.append(track_id)
        if len(previous_ids) == 1 and self.machine.transfer_origin(previous_ids[0], detection.track_id):
            self._forget(previous_ids[0])

    def sweep(self, now: datetime) -> list[StepOutcome]:
        outcomes: list[StepOutcome] = []
        for decision in self.machine.sweep(now):
            self._forget(decision.track_id)
            outcomes.append(StepOutcome(decision, error=f"not_published:{decision.reason}"))
        active = set(self.machine.active_tracks())
        for track_id in [key for key in self._qualities if key not in active]:
            self._forget(track_id)
        return outcomes

    def _forget(self, track_id: str) -> None:
        self._qualities.pop(track_id, None)
        self._motion_evidence.pop(track_id, None)

    def _note_person_motion(
        self, hidden: list[Box], persons: list[Box], moment: datetime
    ) -> None:
        """Keep a lightweight trace of motion hidden by a person box.

        This is the case a plain filter would silently drop: a hand holding an
        unrecognised item is *inside* the person box. We cannot confirm an event
        from it, but losing it without a record makes "why was nothing recorded"
        unanswerable.
        """
        coverage = max(person_coverage(box, tuple(persons)) for box in hidden)
        if self._last_person_note is not None:
            if (moment - self._last_person_note).total_seconds() < 10.0:
                return
        self._last_person_note = moment
        payload = {
            "reason": "person_motion",
            "count": len(hidden),
            "coverage": round(coverage, 3),
            "boxes": [box.as_dict() for box in hidden[:3]],
            "captured_at": moment.isoformat(),
        }
        try:
            self.publisher.write_candidate_note(payload)
        except Exception as exc:  # noqa: BLE001 - a note must never stop capture
            self._log("warning", "candidate_note_failed", error=str(exc))
        self._log(
            "info",
            "candidate_suppressed",
            count=len(hidden),
            coverage=round(coverage, 3),
            note="motion hidden by person box",
        )

    # -- publication -----------------------------------------------------
    def _publish(self, decision: Decision, *, degraded: str | None = None) -> StepOutcome:
        # Select from retained evidence as a whole. Never combine an expired
        # frame's score/area with another frame's geometry.
        history = [
            quality for quality in self._qualities.get(decision.track_id, ())
            if self.ring.get(quality.frame_id) is not None
        ]
        if history and not any(item.area_norm >= self.min_publish_area_norm for item in history):
            self._log("warning", "object_too_small", track_id=decision.track_id)
            return StepOutcome(decision, error="object_too_small")
        history = [item for item in history if item.area_norm >= self.min_publish_area_norm]
        candidate_reason: str | None = None
        if not self.config.publish.publish_motion_only:
            # Use only evidence from this crossing. A detector frame from an
            # earlier crossing or an evicted frame cannot justify publication.
            detected = []
            review_only = []
            for quality in history:
                buffered = self.ring.get(quality.frame_id)
                if buffered is None:
                    continue
                original = next((item for item in buffered.detections
                                 if item.track_id == decision.track_id
                                 and item.origin == "detector"), None)
                if original is None or (
                    original.confidence is not None
                    and original.confidence < self.config.detector.confidence
                ):
                    continue
                if original.class_id in self.config.detector.review_only_class_ids:
                    review_only.append(quality)
                else:
                    detected.append(quality)
            if detected:
                history = detected
            elif review_only:
                history = review_only
                candidate_reason = "detector_review_class"
            else:
                candidate_reason = "weak_detector_only"
        best = choose(history, self.weights)  # type: ignore[arg-type]
        if best is None:
            self._log("warning", "no_frame", track_id=decision.track_id)
            return StepOutcome(decision, error="no_frame")
        frame = self.ring.get(best.frame_id) if self.ring else None
        if frame is None:
            self._log("warning", "frame_evicted", track_id=decision.track_id)
            return StepOutcome(decision, error="frame_evicted")

        box = best.box.clamp(frame.width, frame.height)
        try:
            padded = crop_box(box, frame_width=frame.width, frame_height=frame.height,
                              pad_ratio=self.config.select.pad_ratio,
                              min_side=self.config.select.min_side)
            crop_xyxy = crop_pixels(padded, frame.width, frame.height)
            crop_bytes, crop_width, crop_height = self.cropper.crop(
                frame, Box(*crop_xyxy), self.config.select.jpeg_quality,
            )
        except Exception as exc:  # noqa: BLE001 - a bad crop must not kill capture
            self._log("error", "crop_failed", error=str(exc), track_id=decision.track_id)
            return StepOutcome(decision, error=f"crop_failed:{exc}")

        detections = tuple(
            sanitized
            for sanitized in (
                _sanitize_detection(detection, frame.width, frame.height)
                for detection in frame.detections
                if detection.track_id == decision.track_id
            )
            if sanitized is not None
        )
        motion_evidenced = self._motion_evidence.get(decision.track_id, False)
        # Origin is decided by the frame that will actually be published, not by a
        # sticky per-track dictionary: a track can start as a detector box and be
        # continued by motion blobs after the detector loses it.
        published_origin = next(
            (
                detection.origin
                for detection in frame.detections
                if detection.track_id == decision.track_id
            ),
            "unknown",
        )
        material = EventMaterial(
            event_id=self._event_id(decision.occurred_at),
            occurred_at=decision.occurred_at,
            direction=decision.direction,
            direction_state="confirmed",
            zones=_dedupe(decision.zones_path),
            motion_observed=motion_evidenced,
            detector_version=_version(self.detector_version),
            tracker_version=_version(self.tracker_version),
            crop_frame_id=f"{frame.frame_id}_crop",
            crop_captured_at=frame.captured_at,
            crop_width=crop_width,
            crop_height=crop_height,
            crop=crop_bytes,
            source_frame=frame,
            crop_xyxy=crop_xyxy,
            detections=detections,
            media_type=self.media_type,
        )
        source = {
            "track_id": decision.track_id,
            "primary_track_id": decision.track_id,
            "track_origin": published_origin,
            "detector_version": self.detector_version,
            "tracker_version": self.tracker_version,
            "min_publish_area_norm": self.min_publish_area_norm,
            "degraded": degraded,
            "merged_detections": list(self._merged_notes),
        }

        if candidate_reason is not None:
            # Weak boxes and motion can complete tracking without justifying an
            # upload. Keep the crop locally for a person to review.
            try:
                reason = "motion_only" if published_origin == "motion" else candidate_reason
                candidate = self.publisher.write_candidate(material, reason=reason, source=source)
            except Exception as exc:  # noqa: BLE001
                self._log("error", "candidate_failed", error=str(exc))
                return StepOutcome(decision, error=f"candidate_failed:{exc}")
            self._log(
                "info",
                "candidate_recorded",
                candidate_id=material.event_id,
                direction=decision.direction,
                zones=list(decision.zones_path),
            )
            return StepOutcome(decision, path=candidate.path, contract_mode=None, error="candidate_only")

        try:
            result = self.publisher.publish(material, source=source)
        except QueueFull as exc:
            # Keep the bytes even when the queue refuses them; halting capture
            # forever would just trade one lost event for all later events.
            preserved = self.publisher.preserve_failed(material, reason="queue_full")
            self._log(
                "error",
                "queue_full",
                error=str(exc),
                preserved=str(preserved) if preserved else None,
            )
            return StepOutcome(decision, error="queue_full")
        except Exception as exc:  # noqa: BLE001
            # Never drop bytes: preserve the packet for later manual re-import.
            preserved = self.publisher.preserve_failed(material, reason=str(exc))
            self._log(
                "error",
                "publish_failed",
                error=str(exc),
                event_id=material.event_id,
                preserved=str(preserved) if preserved else None,
            )
            return StepOutcome(decision, error=f"publish_failed:{exc}")

        self._log(
            "info",
            "event_confirmed",
            event_id=result.event_id,
            direction=decision.direction,
            zones=list(decision.zones_path),
            area_norm=round(best.area_norm, 4),
        )
        return StepOutcome(decision, path=result.path, contract_mode=result.contract_mode)

    # -- helpers ---------------------------------------------------------
    @staticmethod
    def _overlap(box: Box, person: Box) -> float:
        ix1 = max(box.x1, person.x1)
        iy1 = max(box.y1, person.y1)
        ix2 = min(box.x2, person.x2)
        iy2 = min(box.y2, person.y2)
        inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
        return min(inter / box.area, 1.0) if box.area > 0 else 0.0

    @staticmethod
    def _event_id(at: datetime) -> str:
        return f"evt_{at.astimezone(timezone.utc).strftime('%Y%m%dT%H%M%S')}_{uuid.uuid4().hex[:8]}"

    def _log(self, level: str, event: str, **fields: Any) -> None:
        if self.logger is None:
            return
        getattr(self.logger, level, self.logger.info)(event, **fields)


def _dedupe(zones: tuple[str, ...]) -> tuple[str, ...]:
    ordered: list[str] = []
    for zone in zones:
        if not ordered or ordered[-1] != zone:
            ordered.append(zone)
    return tuple(ordered)


def _version(value: str | None) -> str | None:
    """Contract caps version strings at 100 chars; never lose an event over it."""
    if not value:
        return None
    return value[:100]


def _sanitize_detection(detection: Detection, width: int, height: int) -> dict[str, Any] | None:
    """Project one detection into contract shape, or drop it.

    A single malformed field must not invalidate the whole packet: the receiver
    would reject it and the event would be lost.
    """
    if not detection.box.is_valid:
        return None
    clamped = detection.box.clamp(width, height)
    if not clamped.is_valid:
        # Clamping an off-frame box can collapse it to zero width.
        return None
    confidence = detection.confidence
    if confidence is not None and not 0.0 <= confidence <= 1.0:
        confidence = None
    class_id = detection.class_id
    if class_id is not None and class_id < 0:
        class_id = None
    label = detection.label[:100] if detection.label else None
    track_id = detection.track_id
    if track_id and not ID_PATTERN.match(track_id):
        track_id = None
    return {
        "box": clamped.normalized(width, height),
        "class_id": class_id,
        "detector_label": label,
        "confidence": confidence,
        "track_id": track_id,
    }


def _merge_overlaps(
    detections: list[Detection], iou_threshold: float
) -> tuple[list[Detection], list[dict[str, Any]]]:
    """Greedy suppression so one physical object gets one track.

    The detector runs NMS per class on purpose (different classes must not
    suppress each other), so the same bottle can be reported as both ``bottle``
    and ``cup``. Same-class boxes merge at the configured IoU; different classes
    only when they almost coincide, because a container and the item inside it
    are two objects, not one. Merged evidence is returned instead of dropped
    silently.
    """
    same_threshold = max(0.45, iou_threshold)
    cross_threshold = max(0.8, same_threshold)
    ordered = sorted(
        (d for d in detections if d.box.is_valid),
        key=lambda d: d.confidence if d.confidence is not None else 0.0,
        reverse=True,
    )
    kept: list[Detection] = []
    notes: list[dict[str, Any]] = []
    for detection in ordered:
        winner: Detection | None = None
        for other in kept:
            threshold = same_threshold if detection.class_id == other.class_id else cross_threshold
            if iou(detection.box, other.box) >= threshold:
                winner = other
                break
        if winner is not None:
            notes.append(
                {
                    "kept_label": winner.label,
                    "kept_class_id": winner.class_id,
                    "dropped_label": detection.label,
                    "dropped_class_id": detection.class_id,
                    "dropped_confidence": detection.confidence,
                    "iou": round(iou(detection.box, winner.box), 3),
                }
            )
            continue
        kept.append(detection)
    return kept, notes
