"""Live/replay runtime loop.

Owns everything the pipeline deliberately does not: timing budgets, motion
gating, thermal degradation and periodic sweeps. Kept separate so the rule
engine can be tested frame-by-frame without a clock.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from .config import Config
from .detector import NullDetector
from .imaging import decode, laplacian_variance, require_cv2
from .motion import MotionGate
from .pipeline import Pipeline
from .thermal import ThermalMonitor, action_for
from .types import Box, Detection, Frame


@dataclass
class RuntimeStats:
    frames: int = 0
    analysed: int = 0
    detections: int = 0
    motion_frames: int = 0
    confirmed: int = 0
    published: int = 0
    candidates: int = 0
    rejected: int = 0
    uncertain: int = 0
    deferred: int = 0
    errors: int = 0
    preserved_dropped: int = 0
    track_reused: int = 0
    track_created: int = 0
    sweeps: int = 0
    queue_overflows: int = 0
    degrade_level: str = "normal"

    def as_dict(self) -> dict[str, Any]:
        return {
            "frames": self.frames,
            "analysed": self.analysed,
            "detections": self.detections,
            "motion_frames": self.motion_frames,
            "confirmed": self.confirmed,
            "published": self.published,
            "candidates": self.candidates,
            "rejected": self.rejected,
            "uncertain": self.uncertain,
            "deferred": self.deferred,
            "errors": self.errors,
            "preserved_dropped": self.preserved_dropped,
            "track_reused": self.track_reused,
            "track_created": self.track_created,
            "sweeps": self.sweeps,
            "queue_overflows": self.queue_overflows,
            "degrade_level": self.degrade_level,
        }


@dataclass
class Runner:
    config: Config
    pipeline: Pipeline
    source_frames: Callable[[], Iterable[Frame]]
    detector: Any = field(default_factory=NullDetector)
    motion: Any = None
    flow: Any = None
    gate: MotionGate | None = None
    thermal_monitor: ThermalMonitor | None = None
    logger: Any = None
    sweep_every_s: float = 1.0
    thermal_every_s: float = 10.0
    clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)
    monotonic: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    replay: bool = False

    def run(self, *, max_frames: int | None = None) -> RuntimeStats:
        stats = RuntimeStats()
        gate = self.gate or MotionGate(
            min_area_norm=self.config.analysis.motion_min_area_norm,
            coast_s=self.config.analysis.motion_coast_s,
        )
        motion_enabled = self.motion is not None
        if not motion_enabled:
            self._log(
                "warning",
                "motion_unavailable",
                note="运动检测不可用：事件将不带运动证据，且纯运动候选无法生成",
            )
        action = action_for(
            None,
            self.config.thermal,
            baseline_input=self.config.detector.input_size,
            baseline_hz=self.config.analysis.detector_hz,
        )
        detect_hz = action.detector_hz or self.config.analysis.detector_hz
        idle_hz = min(self.config.analysis.idle_detector_hz, detect_hz)
        last_detect = float("-inf") if self.replay else 0.0
        last_sweep = last_detect
        last_thermal = 0.0
        clock = self.monotonic
        replay_start = None

        for frame in self.source_frames():
            stats.frames += 1
            if self.replay:
                if replay_start is None:
                    replay_start = frame.captured_at
                now = (frame.captured_at - replay_start).total_seconds()
            else:
                now = clock()
            try:
                if self.thermal_monitor is not None and now - last_thermal >= self.thermal_every_s:
                    last_thermal = now
                    temperature = self.thermal_monitor.hottest()
                    action = action_for(
                        temperature,
                        self.config.thermal,
                        baseline_input=self.config.detector.input_size,
                        baseline_hz=self.config.analysis.detector_hz,
                    )
                    # A static ONNX graph cannot change its input size at runtime,
                    # so only the frequency knobs are applied; the suggested size
                    # is logged for the next model export.
                    detect_hz = action.detector_hz or self.config.analysis.detector_hz
                    idle_hz = min(self.config.analysis.idle_detector_hz, detect_hz)
                    if action.level != stats.degrade_level:
                        stats.degrade_level = action.level
                        self._log(
                            "warning",
                            "thermal_level",
                            level=action.level,
                            temperature=temperature,
                            detector_hz=detect_hz,
                            suggested_input_size=action.input_size,
                            inference=action.inference,
                        )

                motion_boxes: tuple[Box, ...] = ()
                motion_active = False
                if motion_enabled:
                    motion_boxes = self._motion_boxes(frame, stats)
                    motion_active = gate.observe(
                        list(motion_boxes),
                        float(frame.width * frame.height),
                        frame.captured_at,
                    )
                    if motion_boxes:
                        stats.motion_frames += 1

                target_hz = detect_hz if (motion_active or not motion_enabled) else idle_hz
                should_detect = action.inference and (now - last_detect) >= 1.0 / max(target_hz, 0.05)
                detections: list[Detection] = []
                sharpness = 0.0
                if should_detect:
                    last_detect = now
                    stats.analysed += 1
                    try:
                        refine = getattr(self.detector, "detect_motion", None)
                        detections = (refine(frame, motion_boxes)
                                      if refine is not None and action.level == "normal"
                                      else self.detector.detect(frame))
                        roi_errors = (getattr(self.detector, "last_roi_errors", ())
                                      if refine is not None and action.level == "normal" else ())
                        for error in roi_errors:
                            stats.errors += 1
                            self._log("warning", "roi_failed", error=error, frame_id=frame.frame_id)
                        stats.detections += len(detections)
                        sharpness = self._sharpness(frame)
                    except Exception as exc:  # noqa: BLE001 - a bad frame must not stop capture
                        stats.errors += 1
                        self._log("error", "detect_failed", error=str(exc), frame_id=frame.frame_id)

                if self.flow is not None and action.inference:
                    try:
                        detections = self.flow.update(frame, detections)
                    except Exception as exc:  # noqa: BLE001
                        stats.errors += 1
                        self._log("error", "flow_failed", error=str(exc), frame_id=frame.frame_id)
                enriched = frame.with_detections(tuple(detections))
                outcomes = self.pipeline.step(
                    enriched,
                    sharpness=sharpness,
                    motion_boxes=motion_boxes,
                    motion_supported=motion_enabled,
                    degraded=None if stats.degrade_level == "normal" else stats.degrade_level,
                )
                for outcome in outcomes:
                    if outcome.decision.confirmed:
                        stats.confirmed += 1
                    if outcome.published and outcome.contract_mode is not None:
                        stats.published += 1
                    elif outcome.published:
                        stats.candidates += 1
                    if outcome.error == "queue_full":
                        stats.deferred += 1
                        stats.queue_overflows += 1
                        self._log(
                            "error",
                            "queue_full_preserved",
                            pending_bytes=self.pipeline.publisher.pending_bytes(),
                            frames=stats.frames,
                        )
                    elif outcome.error and outcome.error.startswith("not_published:"):
                        stats.rejected += 1
                    elif outcome.error and outcome.error != "candidate_only":
                        stats.errors += 1
                if now - last_sweep >= self.sweep_every_s:
                    last_sweep = now
                    stats.sweeps += 1
                    sweep_at = frame.captured_at if self.replay else self.clock()
                    for expired in self.pipeline.sweep(sweep_at):
                        stats.uncertain += 1
                        self._log(
                            "warning",
                            "track_expired",
                            track_id=expired.decision.track_id,
                            reason=expired.decision.reason,
                            zones=list(expired.decision.zones_path),
                        )
                    self.pipeline.publisher.prune_acked()
                    self.pipeline.publisher.prune_candidates()
                    dropped = self.pipeline.publisher.prune_failed()
                    if dropped:
                        # Preserved bytes are the last copy; losing them is data loss.
                        stats.preserved_dropped += len(dropped)
                        stats.errors += 1
                        self._log(
                            "error",
                            "preserved_dropped",
                            count=len(dropped),
                            names=dropped[:10],
                        )
                    tracker = self.pipeline.tracker
                    stats.track_reused = int(getattr(tracker, "reused", 0))
                    stats.track_created = int(getattr(tracker, "created", 0))
            except Exception as exc:  # noqa: BLE001 - keep the loop alive, record why
                stats.errors += 1
                self._log("error", "frame_failed", error=str(exc), frame_id=frame.frame_id)

            if max_frames is not None and stats.frames >= max_frames:
                break
        return stats

    def _motion_boxes(self, frame: Frame, stats: RuntimeStats) -> tuple[Box, ...]:
        try:
            return tuple(self.motion.boxes(frame))
        except Exception as exc:  # noqa: BLE001 - motion is an accelerator, not a dependency
            stats.errors += 1
            self._log("error", "motion_failed", error=str(exc), frame_id=frame.frame_id)
            return ()

    def _sharpness(self, frame: Frame) -> float:
        try:
            cv2 = require_cv2()
            return laplacian_variance(cv2, decode(cv2, frame.image))
        except Exception:  # noqa: BLE001 - sharpness is a bonus, not a requirement
            return 0.0

    def _log(self, level: str, event: str, **fields: Any) -> None:
        if self.logger is not None:
            getattr(self.logger, level, self.logger.info)(event, **fields)
