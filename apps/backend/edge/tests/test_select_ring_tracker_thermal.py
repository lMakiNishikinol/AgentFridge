"""Frame selection, ring buffering, tracker fallback and the thermal ladder."""

from __future__ import annotations

import pytest

from edge.config import ThermalConfig
from edge.ring import FrameRing
from edge.select import SelectWeights, choose, score, sharpness_score
from edge.synthetic import make_png
from edge.thermal import ThermalMonitor, action_for, apply_to_config
from edge.tracker import IouTracker, PassthroughTracker
from edge.types import Box, Detection, Frame, FrameQuality
from edge.config import default_config
from support import at, detection, frame


def test_motion_cannot_take_over_a_detector_track_between_inference_frames():
    tracker = IouTracker()
    food = Detection(Box(100, 100, 140, 160), confidence=.8, class_id=47)
    original = tracker.update([food], at(0))[0].track_id
    blob = Detection(Box(95, 95, 145, 180), origin="motion")
    motion_id = tracker.update([blob], at(.08))[0].track_id
    assert motion_id != original
    continued = tracker.update([food], at(.17))[0]
    assert continued.track_id == original


# -- selection --------------------------------------------------------------
def quality(frame_id: str, *, area: float, sharp: float = 0.0, margin: float = 0.0,
            overlap: float = 0.0, seconds: float = 0.0) -> FrameQuality:
    return FrameQuality(
        frame_id=frame_id,
        captured_at=at(seconds),
        box=Box(10, 10, 50, 50),
        area_norm=area,
        sharpness=sharp,
        margin_norm=margin,
        overlap_norm=overlap,
    )


def test_bigger_sharper_frame_wins():
    weights = SelectWeights()
    small = quality("a", area=0.02, sharp=0.2)
    big = quality("b", area=0.20, sharp=0.2)

    assert score(big, weights) > score(small, weights)
    assert choose([small, big], weights) is big


def test_person_overlap_penalizes_a_frame():
    weights = SelectWeights()
    clean = quality("a", area=0.2, overlap=0.0)
    covered = quality("b", area=0.2, overlap=1.0)

    assert choose([clean, covered], weights) is clean


def test_ties_resolve_to_the_later_frame():
    weights = SelectWeights()
    early = quality("a", area=0.2, seconds=1.0)
    late = quality("b", area=0.2, seconds=2.0)

    assert choose([late, early], weights) is late


def test_empty_selection_returns_none():
    assert choose([], SelectWeights()) is None


def test_sharpness_score_is_clamped():
    assert sharpness_score(0.0, 500.0) == 0.0
    assert sharpness_score(500.0, 500.0) == 1.0
    assert sharpness_score(5000.0, 500.0) == 1.0
    with pytest.raises(ValueError):
        sharpness_score(1.0, 0.0)


# -- ring -------------------------------------------------------------------
def test_ring_bounds_count_and_bytes():
    ring = FrameRing(max_frames=2, max_bytes=10_000)
    for index in range(3):
        ring.push(frame(index))

    assert len(ring) == 2
    assert ring.latest().frame_id == "f_0002"  # type: ignore[union-attr]

    tiny = FrameRing(max_frames=100, max_bytes=len(make_png(320, 180)) + 1)
    tiny.push(frame(0))
    tiny.push(frame(1))
    assert len(tiny) == 1


def test_ring_replace_get_and_clear():
    ring = FrameRing(max_frames=4, max_bytes=100_000)
    ring.push(frame(0))
    ring.push(frame(1))
    replacement = frame(1).with_detections((detection(),))
    ring.replace(replacement)

    assert ring.get("f_0001").detections  # type: ignore[union-attr]
    assert ring.get("nope") is None
    ring.clear()
    assert len(ring) == 0 and ring.nbytes == 0


def test_replace_keeps_the_byte_budget_honest():
    ring = FrameRing(max_frames=4, max_bytes=100_000)
    ring.push(frame(0))
    before = ring.nbytes
    ring.replace(frame(0, width=320, height=180))
    assert ring.nbytes == before


# -- tracker ----------------------------------------------------------------
def test_iou_tracker_keeps_identity_across_small_moves():
    tracker = IouTracker(iou_threshold=0.3, max_age_s=1.0)
    first = tracker.update([detection(center_y=90)], at(0))
    second = tracker.update([detection(center_y=95)], at(0.2))

    assert first[0].track_id == second[0].track_id


def test_iou_tracker_splits_far_apart_objects_and_expires_tracks():
    tracker = IouTracker(iou_threshold=0.3, max_age_s=0.5)
    first = tracker.update([detection(center_y=20)], at(0))
    far = tracker.update([detection(center_y=400)], at(0.1))
    assert first[0].track_id != far[0].track_id

    later = tracker.update([detection(center_y=400)], at(5.0))
    assert later[0].track_id not in {first[0].track_id, far[0].track_id}


def test_iou_tracker_does_not_hand_identity_to_a_different_sized_object():
    tracker = IouTracker(iou_threshold=0.3, max_age_s=1.0, area_ratio_limit=2.0)
    first = tracker.update([detection(center_y=90, width=40, height=60)], at(0))
    # Same place, but 3x the area: this is a different object, not one moved.
    second = tracker.update([detection(center_y=100, width=120, height=180)], at(0.2))

    assert first[0].track_id != second[0].track_id
    assert tracker.created == 2
    assert tracker.reused == 0


def test_iou_tracker_bridges_a_fast_but_plausible_move():
    tracker = IouTracker(iou_threshold=0.3, max_age_s=1.0)
    first = tracker.update([detection(center_y=90)], at(0))
    second = tracker.update([detection(center_y=150)], at(0.15))

    assert first[0].track_id == second[0].track_id
    assert tracker.reused == 1


def test_passthrough_tracker_requires_an_existing_id():
    tracker = PassthroughTracker()
    with_id = tracker.update([detection(track_id="trk_9")], at(0))
    without_id = tracker.update([detection(track_id=None)], at(0))

    assert [d.track_id for d in with_id] == ["trk_9"]
    assert without_id == []


# -- thermal ----------------------------------------------------------------
def test_thermal_ladder_steps_down():
    config = ThermalConfig()
    normal = action_for(30.0, config, baseline_input=416, baseline_hz=6.0)
    warm = action_for(44.0, config, baseline_input=416, baseline_hz=6.0)
    hot = action_for(50.0, config, baseline_input=416, baseline_hz=6.0)
    critical = action_for(60.0, config, baseline_input=416, baseline_hz=6.0)

    assert normal.level == "normal" and normal.inference
    assert warm.level == "warm" and warm.input_size < 416
    assert hot.level == "hot" and hot.detector_hz is not None and hot.detector_hz <= 6.0
    assert critical.level == "critical" and not critical.inference


def test_thermal_unknown_reading_keeps_normal():
    action = action_for(None, ThermalConfig(), baseline_input=416, baseline_hz=6.0)

    assert action.level == "normal" and action.inference


def test_disabled_thermal_never_degrades():
    action = action_for(99.0, ThermalConfig(enabled=False), baseline_input=416, baseline_hz=6.0)

    assert action.level == "normal"


def test_apply_to_config_carries_the_action():
    config = default_config("edge-data")
    action = action_for(44.0, config.thermal, baseline_input=416, baseline_hz=6.0)
    degraded = apply_to_config(config, action)

    assert degraded.detector.input_size == action.input_size
    assert degraded.analysis.detector_hz == pytest.approx(action.detector_hz)


def test_thermal_monitor_reads_the_hottest_zone(tmp_path):
    root = tmp_path / "thermal"
    for index, value in enumerate((40000, 51000)):
        zone = root / f"thermal_zone{index}"
        zone.mkdir(parents=True)
        (zone / "temp").write_text(str(value), encoding="utf-8")
    (root / "thermal_zone3").mkdir()
    (root / "thermal_zone3" / "temp").write_text("garbage", encoding="utf-8")

    assert ThermalMonitor(str(root)).hottest() == pytest.approx(51.0)
    assert ThermalMonitor(str(tmp_path / "absent")).hottest() is None
