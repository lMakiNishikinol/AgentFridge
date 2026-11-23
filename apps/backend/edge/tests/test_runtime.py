"""Runtime loop: detection budget, motion gating, thermal degradation, isolation."""

from __future__ import annotations

from dataclasses import replace

from edge.config import default_config
from edge.pipeline import Pipeline
from edge.publish import Publisher
from edge.runtime import Runner
from edge.synthetic import SyntheticCropper
from edge.tracker import PassthroughTracker
from edge.types import Frame
from support import BASE, SingleTrackTracker, at, crossing_frames, detection

CENTERS = (40, 40, 85, 90, 130, 135)


class EchoDetector:
    version = "echo"

    def __init__(self, *, fail: bool = False, on_call=None) -> None:
        self.fail = fail
        self.calls = 0
        self.on_call = on_call

    def detect(self, frame: Frame):
        self.calls += 1
        if self.on_call is not None:
            self.on_call(frame)
        if self.fail:
            raise RuntimeError("detector exploded")
        return list(frame.detections)


class FixedThermal:
    def __init__(self, temperature: float | None) -> None:
        self.temperature = temperature
        self.reads = 0

    def hottest(self) -> float | None:
        self.reads += 1
        return self.temperature


class BoxesFromSequence:
    """Motion source that reports the same path the frames walk."""

    def __init__(self, centers=CENTERS, *, always_empty: bool = False) -> None:
        self.centers = centers
        self.always_empty = always_empty
        self.calls = 0

    def boxes(self, frame: Frame):
        index = self.calls
        self.calls += 1
        if self.always_empty:
            return []
        return [detection(center_y=self.centers[min(index, len(self.centers) - 1)]).box]


def build(
    tmp_path,
    *,
    detector=None,
    thermal=None,
    thermal_every_s: float = 10.0,
    motion=None,
    tracker=None,
    detect_hz: float = 1000.0,
    idle_hz: float = 1.0,
    step_s: float = 5.0,
):
    config = default_config(str(tmp_path / "data"))
    config = replace(
        config,
        analysis=replace(
            config.analysis, detector_hz=detect_hz, idle_detector_hz=min(idle_hz, detect_hz)
        ),
    )
    publisher = Publisher(config.publish)
    publisher.ensure_layout()
    pipeline = Pipeline(
        config=config,
        tracker=tracker or PassthroughTracker(),
        cropper=SyntheticCropper(),
        publisher=publisher,
        detector_version="echo",
        tracker_version="trk",
        media_type="image/png",
        logger=None,
    )
    state = {"now": BASE, "tick": 0.0}

    def fake_monotonic() -> float:
        state["tick"] += step_s
        return state["tick"]

    echo = detector or EchoDetector(on_call=lambda frame: state.update(now=frame.captured_at))
    runner = Runner(
        config=config,
        pipeline=pipeline,
        source_frames=lambda: iter(crossing_frames(CENTERS)),
        detector=echo,
        motion=motion,
        thermal_monitor=thermal,
        thermal_every_s=thermal_every_s,
        clock=lambda: state["now"],
        monotonic=fake_monotonic,
        sleep=lambda seconds: None,
    )
    return publisher, runner, echo


def test_runtime_publishes_the_crossing(tmp_path):
    publisher, runner, detector = build(tmp_path)
    stats = runner.run()

    assert stats.frames == 6
    assert stats.confirmed == 1
    assert stats.published == 1
    assert detector.calls == 6
    assert len(publisher.pending()) == 1


def test_detector_failure_does_not_stop_the_loop(tmp_path):
    publisher, runner, _ = build(tmp_path, detector=EchoDetector(fail=True))
    stats = runner.run()

    assert stats.frames == 6
    assert stats.errors >= 1
    assert stats.confirmed == 0
    assert publisher.pending() == []


def test_replay_does_not_skip_nominal_6hz_slots_at_12fps(tmp_path):
    seen = []
    detector = EchoDetector(on_call=lambda frame: seen.append(frame.frame_id))
    _, runner, _ = build(tmp_path, detector=detector, detect_hz=6.0)
    frames = crossing_frames(CENTERS * 2)
    runner.replay = True
    runner.source_frames = lambda: (
        replace(item, captured_at=at(index / 12)) for index, item in enumerate(frames)
    )

    runner.run()

    assert seen == [item.frame_id for item in frames[::2]]


def test_motion_only_run_records_candidates_instead_of_events(tmp_path):
    publisher, runner, detector = build(
        tmp_path,
        motion=BoxesFromSequence(),
        tracker=SingleTrackTracker(),
        detector=EchoDetector(),
    )
    # EchoDetector returns the frames' own detections; strip them to force motion-only.
    runner.source_frames = lambda: iter(
        [item.with_detections(()) for item in crossing_frames(CENTERS)]
    )
    stats = runner.run()

    assert stats.candidates == 1
    assert stats.published == 0
    assert stats.errors == 0
    assert publisher.pending() == []


def test_idle_gate_throttles_detection_when_nothing_moves(tmp_path):
    _, runner, detector = build(
        tmp_path,
        motion=BoxesFromSequence(always_empty=True),
        tracker=SingleTrackTracker(),
        detect_hz=1000.0,
        idle_hz=0.01,
        step_s=5.0,
    )
    stats = runner.run()

    assert stats.frames == 6
    assert stats.analysed == 1  # idle interval is 100 s, the loop only spans 25 s
    assert detector.calls == 1


def test_critical_temperature_suspends_inference(tmp_path):
    publisher, runner, detector = build(
        tmp_path, thermal=FixedThermal(80.0), thermal_every_s=0.0
    )
    stats = runner.run()

    assert stats.degrade_level == "critical"
    assert detector.calls == 0
    assert stats.published == 0


def test_cool_device_keeps_normal_level(tmp_path):
    publisher, runner, detector = build(
        tmp_path, thermal=FixedThermal(35.0), thermal_every_s=0.0
    )
    stats = runner.run()

    assert stats.degrade_level == "normal"
    assert stats.published == 1


def test_queue_full_preserves_bytes_and_keeps_running(tmp_path):
    publisher, runner, detector = build(tmp_path)
    publisher.pending_bytes = lambda: 10**12  # type: ignore[method-assign]
    stats = runner.run()

    # Capture must continue (later crossings still matter) and the refused
    # packet's bytes must be preserved rather than dropped.
    assert stats.queue_overflows >= 1
    assert stats.deferred >= 1
    assert stats.frames == 6
    assert list((tmp_path / "data" / "failed").iterdir())


def test_max_frames_stops_the_loop(tmp_path):
    publisher, runner, detector = build(tmp_path)
    stats = runner.run(max_frames=2)

    assert stats.frames == 2
    assert stats.published == 0
