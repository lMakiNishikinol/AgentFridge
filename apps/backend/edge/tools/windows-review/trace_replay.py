"""Run the frozen edge replay with an optional, separate per-frame NDJSON trace."""

from __future__ import annotations

import argparse
import json
from contextlib import ExitStack, closing
from functools import wraps
from math import isfinite
from pathlib import Path
from unittest.mock import patch


def _number(value):
    if value is None:
        return None
    result = float(value)
    return result if isfinite(result) else None


def _box(box):
    return [_number(part) for part in box.as_tuple()]


def _detection(detection):
    return {
        "box": _box(detection.box),
        "confidence": _number(detection.confidence),
        "class_id": None if detection.class_id is None else int(detection.class_id),
        "label": detection.label,
        "origin": detection.origin,
        "track_id": detection.track_id,
    }


class FrameTrace:
    def __init__(self, stream):
        self.stream = stream
        self.first_timestamp = None
        self.frame_count = 0
        self.row = None

    def wrap_source(self, original):
        @wraps(original)
        def frames(source, *args, **kwargs):
            with closing(original(source, *args, **kwargs)) as source_frames:
                for frame in source_frames:
                    if self.first_timestamp is None:
                        self.first_timestamp = frame.captured_at
                    self.frame_count += 1
                    self.row = {
                        "schema_version": 1,
                        "frame": self.frame_count,
                        "frame_id": frame.frame_id,
                        "media_time_s": (frame.captured_at - self.first_timestamp).total_seconds(),
                        "width": frame.width,
                        "height": frame.height,
                        "detections": None,
                        "motion_boxes": None,
                        "flow": None,
                        "tracks": None,
                        "zones": None,
                        "decisions": None,
                        "errors": {},
                    }
                    try:
                        yield frame
                    finally:
                        row, self.row = self.row, None
                        self.stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")

        return frames

    def wrap_stage(self, original, field, project):
        @wraps(original)
        def capture(instance, *args, **kwargs):
            try:
                result = original(instance, *args, **kwargs)
            except Exception as exc:
                if self.row is not None:
                    self.row["errors"][field] = type(exc).__name__
                raise
            if self.row is not None:
                self.row[field] = project(result)
            return result

        return capture

    def wrap_ring(self, original):
        @wraps(original)
        def push(ring, frame):
            result = original(ring, frame)
            if self.row is not None and self.row["frame_id"] == frame.frame_id:
                self.row["tracks"] = [_detection(detection) for detection in frame.detections]
            return result

        return push

    def wrap_zone(self, original):
        @wraps(original)
        def observe(machine, observation):
            result = original(machine, observation)
            if self.row is not None:
                self.row["zones"].append({
                    "track_id": observation.track_id,
                    "box": _box(observation.box),
                    "zone": observation.zone,
                    "motion_observed": observation.motion_observed,
                    "origin": observation.detection.origin if observation.detection else None,
                })
            return result

        return observe

    def wrap_pipeline(self, original, phase):
        @wraps(original)
        def collect(pipeline, *args, **kwargs):
            row = self.row
            if row is not None and phase == "step":
                row["zones"] = []
                row["decisions"] = []
            try:
                outcomes = original(pipeline, *args, **kwargs)
            except Exception as exc:
                if row is not None:
                    row["errors"][phase] = type(exc).__name__
                raise
            if row is not None:
                for outcome in outcomes:
                    decision = outcome.decision
                    row["decisions"].append({
                        "phase": phase,
                        "track_id": decision.track_id,
                        "action": decision.action,
                        "direction": decision.direction,
                        "reason": decision.reason,
                        "zones_path": list(decision.zones_path),
                        "published": outcome.published,
                        "output_kind": (
                            "event" if outcome.contract_mode else "candidate"
                        ) if outcome.published else None,
                        "contract_mode": outcome.contract_mode,
                        "error": outcome.error,
                    })
            return outcomes

        return collect


def replay(trace_path: Path, replay_args: list[str]) -> int:
    from edge import cli
    from edge.capture import Cv2Source
    from edge.detector import YoloOnnxDetector
    from edge.flow import SparseObjectFlow
    from edge.motion import Mog2Motion
    from edge.pipeline import Pipeline
    from edge.ring import FrameRing
    from edge.zones import ZoneStateMachine

    with trace_path.open("x", encoding="utf-8", newline="\n") as stream, ExitStack() as hooks:
        trace = FrameTrace(stream)
        hooks.enter_context(patch.object(Cv2Source, "frames", trace.wrap_source(Cv2Source.frames)))
        hooks.enter_context(patch.object(YoloOnnxDetector, "detect", trace.wrap_stage(
            YoloOnnxDetector.detect, "detections", lambda result: [_detection(item) for item in result],
        )))
        hooks.enter_context(patch.object(Mog2Motion, "boxes", trace.wrap_stage(
            Mog2Motion.boxes, "motion_boxes", lambda result: [_box(box) for box in result],
        )))
        hooks.enter_context(patch.object(SparseObjectFlow, "update", trace.wrap_stage(
            SparseObjectFlow.update, "flow",
            lambda result: [_detection(item) for item in result if item.origin == "flow"],
        )))
        hooks.enter_context(patch.object(FrameRing, "push", trace.wrap_ring(FrameRing.push)))
        hooks.enter_context(patch.object(ZoneStateMachine, "observe", trace.wrap_zone(ZoneStateMachine.observe)))
        hooks.enter_context(patch.object(Pipeline, "step", trace.wrap_pipeline(Pipeline.step, "step")))
        hooks.enter_context(patch.object(Pipeline, "sweep", trace.wrap_pipeline(Pipeline.sweep, "sweep")))
        return cli.main(["replay", *replay_args])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trace", required=True, type=Path)
    parser.add_argument("--video", required=True)
    parser.add_argument("--config", required=True)
    parser.add_argument("--max-frames", type=int)
    options = parser.parse_args(argv)
    arguments = ["--video", options.video, "--config", options.config]
    if options.max_frames is not None:
        if options.max_frames < 1:
            parser.error("--max-frames must be positive")
        arguments.extend(("--max-frames", str(options.max_frames)))
    try:
        return replay(options.trace, arguments)
    except OSError as exc:
        parser.exit(2, f"trace replay error: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
