"""Pipeline integration: one action -> how many packets, with what content."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import timedelta

import pytest
from edge.config import default_config
from edge.pipeline import Pipeline
from edge.publish import Publisher
from edge.ring import FrameRing
from edge.synthetic import SyntheticCropper
from edge.tracker import PassthroughTracker
from support import SingleTrackTracker, crossing_frames, detection, frame


def build(tmp_path, tracker=None, *, invert=False):
    config = default_config(str(tmp_path / "data"))
    config = replace(config, zone=replace(config.zone, invert=invert))
    publisher = Publisher(config.publish)
    publisher.ensure_layout()
    pipeline = Pipeline(
        config=config,
        tracker=tracker or PassthroughTracker(),
        cropper=SyntheticCropper(),
        publisher=publisher,
        detector_version="yolov8n-416-onnx",
        tracker_version="iou-v1",
        media_type="image/png",
    )
    return publisher, pipeline


def run(pipeline, frames):
    outcomes = []
    for item in frames:
        outcomes.extend(pipeline.step(item))
    return outcomes


def test_one_complete_crossing_publishes_exactly_one_packet(tmp_path):
    publisher, pipeline = build(tmp_path)
    outcomes = run(pipeline, crossing_frames((40, 40, 85, 90, 130, 135)))

    published = [outcome for outcome in outcomes if outcome.published]
    assert len(published) == 1
    assert published[0].decision.direction == "in"
    assert published[0].contract_mode == "strict"
    assert len(publisher.pending()) == 1

    metadata = json.loads((published[0].path / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["frames"][0]["frame_id"].endswith("_crop")
    assert len(metadata["frames"]) == 1
    source = json.loads((published[0].path / "source.json").read_text(encoding="utf-8"))
    assert source["source_frame_id"] in {"f_0002", "f_0003", "f_0004", "f_0005"}
    assert metadata["direction"] == "in"
    assert metadata["evidence"]["zones"] == ["outside", "gate", "inside"]
    assert source["detections"][0]["track_id"] == "trk_1"
    assert source["detections"][0]["detector_label"] == "bottle"


@pytest.mark.parametrize('centers,direction,zones', [
    ((135,130,90,85,40,40), 'in', ['outside','gate','inside']),
    ((40,40,85,90,130,135), 'out', ['inside','gate','outside']),
])
def test_top_down_door_mount_keeps_semantic_direction(tmp_path, centers, direction, zones):
    publisher, pipeline = build(tmp_path, invert=True)
    outcomes = run(pipeline, crossing_frames(centers))
    published = [outcome for outcome in outcomes if outcome.published]
    assert len(published) == 1, [(o.decision.direction, o.error) for o in outcomes]
    metadata = json.loads((published[0].path / 'metadata.json').read_bytes())
    assert metadata['direction'] == direction
    assert metadata['evidence']['zones'] == zones


def test_retreat_publishes_nothing(tmp_path):
    publisher, pipeline = build(tmp_path)
    outcomes = run(pipeline, crossing_frames((40, 40, 85, 90, 40, 40)))

    assert not [outcome for outcome in outcomes if outcome.published]
    assert publisher.pending() == []
    assert any(outcome.error == "not_published:retreat" for outcome in outcomes)


def test_person_only_never_produces_an_event(tmp_path):
    publisher, pipeline = build(tmp_path)
    frames = [frame(index, center_y=center_y, class_id=0) for index, center_y in
              enumerate((40, 40, 85, 90, 130, 135))]
    outcomes = run(pipeline, frames)

    assert outcomes == []
    assert publisher.pending() == []


def test_unknown_object_without_a_known_class_is_kept(tmp_path):
    publisher, pipeline = build(tmp_path)
    frames = [frame(index, center_y=center_y, class_id=None) for index, center_y in
              enumerate((40, 40, 85, 90, 130, 135))]
    outcomes = run(pipeline, frames)

    published = [outcome for outcome in outcomes if outcome.published]
    assert len(published) == 1
    source = json.loads((published[0].path / "source.json").read_text(encoding="utf-8"))
    assert source["detections"][0]["class_id"] is None


def test_tiny_object_is_not_published(tmp_path):
    publisher, pipeline = build(tmp_path)
    frames = [
        frame(
            index,
            center_y=center_y,
            detections=(detection(center_y=center_y, width=2, height=2),),
        )
        for index, center_y in enumerate((40, 40, 85, 90, 130, 135))
    ]
    outcomes = run(pipeline, frames)

    assert not [outcome for outcome in outcomes if outcome.published]
    assert any(outcome.error == "object_too_small" for outcome in outcomes)


def test_second_complete_reverse_crossing_publishes_a_second_packet(tmp_path):
    publisher, pipeline = build(tmp_path)
    centers = (40, 40, 85, 90, 130, 135, 130, 90, 85, 40, 40)
    outcomes = run(pipeline, crossing_frames(centers))

    published = [outcome for outcome in outcomes if outcome.published]
    assert len(published) == 2
    assert [outcome.decision.direction for outcome in published] == ["in", "out"]
    assert len(publisher.pending()) == 2


def test_queue_full_is_reported_without_publishing(tmp_path):
    publisher, pipeline = build(tmp_path)
    publisher.pending_bytes = lambda: 10**12  # type: ignore[method-assign]
    outcomes = run(pipeline, crossing_frames((40, 40, 85, 90, 130, 135)))

    assert not [outcome for outcome in outcomes if outcome.published]
    assert any(outcome.error == "queue_full" for outcome in outcomes)


def test_motion_only_candidate_is_kept_as_review_record_not_an_event(tmp_path):
    """A motion blob is not an object trajectory: keep it, never claim direction."""
    publisher, pipeline = build(tmp_path, tracker=SingleTrackTracker())
    centers = (40, 40, 85, 90, 130, 135)
    outcomes = []
    for index, center_y in enumerate(centers):
        blank = frame(index, center_y=center_y).with_detections(())
        outcomes.extend(
            pipeline.step(
                blank,
                motion_boxes=(detection(center_y=center_y).box,),
                motion_supported=True,
            )
        )

    recorded = [outcome for outcome in outcomes if outcome.published]
    assert len(recorded) == 1
    assert recorded[0].error == "candidate_only"
    assert recorded[0].contract_mode is None
    assert publisher.pending() == []
    assert list((tmp_path / "data" / "events").iterdir()) == []

    candidate = json.loads((recorded[0].path / "candidate.json").read_text(encoding="utf-8"))
    assert candidate["reason"] == "motion_only"
    assert candidate["direction_hint"] == "in"
    assert candidate["zones"] == ["outside", "gate", "inside"]
    crops = [item.name for item in recorded[0].path.iterdir() if item.name.endswith("_crop.png")]
    assert len(crops) == 1


def test_motion_only_can_be_published_when_explicitly_enabled(tmp_path):
    publisher, pipeline = build(tmp_path, tracker=SingleTrackTracker())
    pipeline.config = replace(
        pipeline.config,
        publish=replace(pipeline.config.publish, publish_motion_only=True),
    )
    centers = (40, 40, 85, 90, 130, 135)
    outcomes = []
    for index, center_y in enumerate(centers):
        blank = frame(index, center_y=center_y).with_detections(())
        outcomes.extend(
            pipeline.step(
                blank,
                motion_boxes=(detection(center_y=center_y).box,),
                motion_supported=True,
            )
        )

    published = [outcome for outcome in outcomes if outcome.contract_mode]
    assert len(published) == 1
    source = json.loads((published[0].path / "source.json").read_text(encoding="utf-8"))
    assert source["detections"][0]["class_id"] is None


def test_person_motion_never_becomes_a_candidate(tmp_path):
    """Person/hand motion is the P0 the reviewers reproduced; it must stay silent."""
    publisher, pipeline = build(tmp_path, tracker=SingleTrackTracker())
    centers = (40, 40, 85, 90, 130, 135)
    box = detection(center_y=40).box
    outcomes = []
    for index, center_y in enumerate(centers):
        person = detection(center_y=center_y, track_id=None, class_id=0, width=120, height=170)
        outcomes.extend(
            pipeline.step(
                frame(index, center_y=center_y, detections=(person,)),
                motion_boxes=(box,),
                motion_supported=True,
            )
        )

    assert [outcome for outcome in outcomes if outcome.published] == []
    assert publisher.pending() == []
    # Person-hidden motion is recorded as a lightweight note (no images, no event).
    notes = list((tmp_path / "data" / "candidates").iterdir())
    assert len(notes) == 1
    assert (notes[0] / "note.json").is_file()
    assert not [item for item in notes[0].iterdir() if item.suffix == ".png"]


def test_dilated_motion_blob_is_merged_into_the_detection(tmp_path):
    """MOG2 dilation must not create a second track for the same object."""
    from edge.candidates import MotionCandidates

    detected = detection(center_y=90, width=40, height=60)
    dilated = detected.box.pad(1.0)  # IoU ~0.33 with the detection, fully containing it

    synthesized = MotionCandidates(min_area_norm=0.0).synthesize(
        (dilated,), (detected,), frame_area=320 * 180
    )

    assert synthesized == []


def test_static_detection_without_motion_evidence_is_ignored(tmp_path):
    """When motion is authoritative, an unmoving detection is not a crossing."""
    publisher, pipeline = build(tmp_path)
    centers = (40, 40, 85, 90, 130, 135)
    outcomes = []
    for index, center_y in enumerate(centers):
        outcomes.extend(
            pipeline.step(
                frame(index, center_y=center_y),
                motion_boxes=(),  # no motion anywhere
                motion_supported=True,
            )
        )

    assert not [outcome for outcome in outcomes if outcome.published]
    assert publisher.pending() == []


def test_weak_detection_without_motion_never_counts_as_a_crossing(tmp_path):
    publisher, pipeline = build(tmp_path)
    centers = (40, 40, 85, 90, 130, 135)

    outcomes = []
    for index, center_y in enumerate(centers):
        weak = frame(
            index,
            center_y=center_y,
            detections=(detection(center_y=center_y, confidence=0.12),),
        )
        outcomes.extend(pipeline.step(weak, motion_supported=True, motion_boxes=()))

    assert not [outcome for outcome in outcomes if outcome.published]


@pytest.mark.parametrize("strong_anchor", [False, True])
def test_weak_detection_with_motion_needs_a_strong_frame_to_upload(tmp_path, strong_anchor):
    publisher, pipeline = build(tmp_path)
    centers = (40, 40, 85, 90, 130, 135)

    outcomes = []
    for index, center_y in enumerate(centers):
        weak = frame(
            index,
            center_y=center_y,
            detections=(detection(
                center_y=center_y, confidence=0.8 if strong_anchor and index == 2 else 0.12
            ),),
        )
        outcomes.extend(
            pipeline.step(
                weak,
                motion_supported=True,
                motion_boxes=(detection(center_y=center_y).box,),
            )
        )

    [outcome] = [item for item in outcomes if item.published]
    if strong_anchor:
        assert outcome.contract_mode == "strict"
        assert len(publisher.pending()) == 1
    else:
        assert outcome.error == "candidate_only"
        assert publisher.pending() == []
        candidate = json.loads((outcome.path / "candidate.json").read_bytes())
        assert candidate["reason"] == "weak_detector_only"


def test_small_food_inside_arm_sized_motion_still_has_zone_evidence(tmp_path):
    from edge.types import Box

    publisher, pipeline = build(tmp_path)
    outcomes = []
    for item in crossing_frames((40, 40, 85, 90, 130, 135)):
        # A food-sized detector box has low IoU with the whole moving arm.
        outcomes.extend(pipeline.step(
            item, motion_supported=True, motion_boxes=(Box(90, 0, 230, 180),)
        ))
    assert len([outcome for outcome in outcomes if outcome.published]) == 1
    assert len(publisher.pending()) == 1


@pytest.mark.parametrize("cancellation_confidence", [0.12, 0.8])
def test_retreat_cannot_lend_strong_evidence_to_the_next_crossing(tmp_path, cancellation_confidence):
    publisher, pipeline = build(tmp_path)
    centers = (40, 40, 85, 90, 40, 40, 85, 90, 130, 135)
    outcomes = []
    for index, center_y in enumerate(centers):
        confidence = cancellation_confidence if index == 5 else (0.8 if index < 4 else 0.12)
        item = detection(center_y=center_y, confidence=confidence)
        outcomes.extend(pipeline.step(
            frame(index, detections=(item,)),
            motion_supported=True,
            motion_boxes=(item.box,),
        ))

    assert [item.error for item in outcomes] == ["not_published:retreat", "candidate_only"]
    assert publisher.pending() == []


def test_cancelled_track_without_history_does_not_break_the_next_handoff(tmp_path):
    publisher, pipeline = build(tmp_path)
    centers = (40, 40, 85, 90, 40, 40)
    outcomes = []
    for index, center_y in enumerate(centers):
        item = detection(center_y=center_y, confidence=0.8 if index < 4 else 0.12)
        outcomes.extend(pipeline.step(
            frame(index, detections=(item,)),
            motion_supported=True,
            motion_boxes=(item.box,),
        ))

    # The rejected attempt keeps no frame, so its quality record is empty.
    assert [item.error for item in outcomes] == ["not_published:retreat"]
    assert pipeline._qualities["trk_1"] == []

    # A second object first seen in the gate zone asks for a motion handoff.
    arrival = detection(center_y=90, track_id="trk_2")
    pipeline.step(
        frame(len(centers), detections=(arrival,)),
        motion_supported=True,
        motion_boxes=(arrival.box,),
    )
    assert pipeline._qualities["trk_1"] == []
    assert publisher.pending() == []


def test_failed_publication_cannot_lend_strong_evidence_to_reverse(tmp_path, monkeypatch):
    publisher, pipeline = build(tmp_path)
    monkeypatch.setattr(publisher, "pending_bytes", lambda: 10**12)
    centers = (40, 40, 85, 90, 130, 135, 90, 85, 40, 35)
    outcomes = []
    for index, center_y in enumerate(centers):
        item = detection(center_y=center_y, confidence=0.8 if index < 4 else 0.12)
        outcomes.extend(pipeline.step(
            frame(index, detections=(item,)),
            motion_supported=True,
            motion_boxes=(item.box,),
        ))

    assert [(item.decision.direction, item.error) for item in outcomes] == [
        ("in", "queue_full"), ("out", "candidate_only"),
    ]
    assert publisher.pending() == []


@pytest.mark.parametrize("other_detection", [False, True])
def test_review_class_alone_is_local_but_mixed_evidence_can_upload(tmp_path, other_detection):
    publisher, pipeline = build(tmp_path)
    pipeline.config = replace(
        pipeline.config, detector=replace(pipeline.config.detector, review_only_class_ids=(26,))
    )
    centers = (40, 40, 85, 90, 130, 135)
    frames = [
        frame(index, detections=(detection(
            center_y=y, class_id=39 if other_detection and index == 2 else 26,
        ),))
        for index, y in enumerate(centers)
    ]
    outcome, = run(pipeline, frames)
    if other_detection:
        assert len(publisher.pending()) == 1
        source = json.loads((outcome.path / "source.json").read_bytes())
        assert source["detections"][0]["class_id"] == 39
    else:
        assert publisher.pending() == []
        candidate = json.loads((outcome.path / "candidate.json").read_bytes())
        assert candidate["reason"] == "detector_review_class"


@pytest.mark.parametrize("gap", [0.1, 0.4])
def test_gate_detection_can_inherit_only_recent_matching_motion_origin(tmp_path, gap):
    from edge.tracker import IouTracker
    from edge.types import Box
    from support import at

    publisher, pipeline = build(tmp_path, tracker=IouTracker())
    outcomes = []
    for index, y in enumerate((40, 55, 73, 78, 86, 110, 121)):
        item = detection(center_y=y)
        if index < 3:
            # A large detection covering the scene is not this foreground object.
            raw = (replace(item, box=Box(2, 2, 318, 178), class_id=68),)
        else:
            raw = (item,)
        timestamp = index * 0.1 if index < 3 else 0.2 + gap + (index - 3) * 0.1
        current = replace(frame(index, detections=raw), captured_at=at(timestamp))
        outcomes.extend(pipeline.step(current, motion_supported=True, motion_boxes=(item.box,)))

    published = [item for item in outcomes if item.contract_mode == "strict"]
    if gap == 0.1:
        [event] = published
        assert event.decision.zones_path == ("outside", "gate", "inside")
        assert len(publisher.pending()) == 1
        source = json.loads((event.path / "source.json").read_bytes())
        assert source["detections"][0]["class_id"] == 39
    else:
        assert published == []
        assert publisher.pending() == []


def test_two_classes_on_one_object_publish_one_event(tmp_path):
    """The detector runs NMS per class, so one bottle can arrive twice."""
    publisher, pipeline = build(tmp_path)
    centers = (40, 40, 85, 90, 130, 135)
    outcomes = []
    for index, center_y in enumerate(centers):
        duplicate = (
            detection(center_y=center_y, class_id=39, label="bottle"),
            detection(center_y=center_y + 3, class_id=41, label="cup", confidence=0.55),
        )
        outcomes.extend(pipeline.step(frame(index, center_y=center_y, detections=duplicate)))

    published = [outcome for outcome in outcomes if outcome.published]
    assert len(published) == 1
    source = json.loads((published[0].path / "source.json").read_text(encoding="utf-8"))
    assert len(source["detections"]) == 1


def test_evicted_frame_falls_back_to_a_frame_that_still_sees_the_track(tmp_path):
    publisher, pipeline = build(tmp_path)
    pipeline.ring = FrameRing(max_frames=1, max_bytes=10_000_000)
    outcomes = run(pipeline, crossing_frames((40, 40, 85, 90, 130, 135)))

    published = [outcome for outcome in outcomes if outcome.published]
    assert len(published) == 1


def test_queue_full_keeps_bytes_through_the_real_capacity_path(tmp_path):
    """No monkeypatching: a genuinely oversized crop must not vanish."""
    from edge.config import PublishConfig
    from edge.publish import Publisher
    from edge.synthetic import make_png
    from edge.types import Frame
    from support import NoisyCropper, at

    config = default_config(str(tmp_path / "data"))
    publisher = Publisher(
        PublishConfig(data_dir=str(tmp_path / "data"), max_queue_bytes=1024 * 1024)
    )
    publisher.ensure_layout()
    pipeline = Pipeline(
        config=config,
        tracker=PassthroughTracker(),
        cropper=NoisyCropper(),
        publisher=publisher,
        detector_version="d",
        tracker_version="t",
        media_type="image/png",
    )
    size = 800
    image = make_png(size, size)
    frames = [
        Frame(
            frame_id=f"big_{index}",
            captured_at=at(index),
            width=size,
            height=size,
            image=image,
            media_type="image/png",
            detections=(
                detection(center_x=400, center_y=center_y, width=600, height=600),
            ),
        )
        for index, center_y in enumerate((250, 250, 380, 420, 600, 700))
    ]
    outcomes = run(pipeline, frames)

    assert not [outcome for outcome in outcomes if outcome.contract_mode]
    assert any(outcome.error == "queue_full" for outcome in outcomes)
    failed = list((tmp_path / "data" / "failed").iterdir())
    assert len(failed) == 1
    assert any(item.suffix == ".png" for item in failed[0].iterdir())


def test_rejected_crossings_are_written_to_the_log(tmp_path):
    """'No event today' must be explainable from the log, not from guesswork."""
    from edge.logs import JsonlLogger

    log_path = tmp_path / "edge.jsonl"
    logger = JsonlLogger(log_path, echo=False)
    publisher, pipeline = build(tmp_path)
    pipeline.logger = logger

    run(pipeline, crossing_frames((40, 40, 85, 90, 40, 40)))
    logger.info("done")

    lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
    rejected = [item for item in lines if item["event"] == "crossing_rejected"]
    assert rejected and rejected[0]["reason"] == "retreat"


def test_selects_available_detector_frame_when_motion_completes_crossing(tmp_path):
    """The crop and its detector evidence come from the same buffered frame."""
    publisher, pipeline = build(tmp_path, tracker=SingleTrackTracker())
    centers = (40, 40, 85, 90, 130, 135)
    outcomes = []
    for index, center_y in enumerate(centers):
        detections = (
            (detection(center_y=center_y),) if index < 2 else ()
        )
        blank = frame(index, center_y=center_y).with_detections(detections)
        outcomes.extend(
            pipeline.step(
                blank,
                motion_boxes=(detection(center_y=center_y).box,),
                motion_supported=True,
            )
        )

    published = [outcome for outcome in outcomes if outcome.contract_mode]
    assert len(published) == 1
    source = json.loads((published[0].path / "source.json").read_bytes())
    assert source["source_frame_id"] in {
        frame(index, center_y=center).frame_id for index, center in enumerate(centers[:2])
    }


def test_container_and_item_are_not_merged_when_both_are_real(tmp_path):
    publisher, pipeline = build(tmp_path)
    from edge.pipeline import _merge_overlaps

    container = detection(center_y=90, width=200, height=150, confidence=0.92, class_id=39)
    item = detection(center_y=100, width=145, height=110, confidence=0.55, class_id=41)
    kept, notes = _merge_overlaps([container, item], 0.45)

    assert len(kept) == 2 and notes == []


def test_out_of_frame_box_is_dropped_instead_of_invalidating_the_packet(tmp_path):
    from edge.pipeline import _sanitize_detection

    fully_outside = detection(center_x=400, center_y=90, width=100, height=60)
    assert _sanitize_detection(fully_outside, 320, 180) is None
    assert _sanitize_detection(detection(center_y=90), 320, 180) is not None


def test_second_event_reports_only_its_own_crossing_window(tmp_path):
    publisher, pipeline = build(tmp_path)
    centers = (40, 40, 85, 90, 130, 135, 130, 90, 85, 40, 40)
    outcomes = run(pipeline, crossing_frames(centers))

    published = [outcome for outcome in outcomes if outcome.published]
    assert len(published) == 2
    windows = []
    for outcome in published:
        metadata = json.loads((outcome.path / "metadata.json").read_text(encoding="utf-8"))
        windows.append(metadata["evidence"]["zones"])
    assert windows[0] == ["outside", "gate", "inside"]
    assert windows[1] == ["inside", "gate", "outside"]


def test_event_id_timestamp_is_utc(tmp_path):
    publisher, pipeline = build(tmp_path)
    outcomes = run(pipeline, crossing_frames((40, 40, 85, 90, 130, 135)))
    published = [outcome for outcome in outcomes if outcome.published]

    assert published[0].path.name.startswith("evt_20260101T1200")


def test_sweep_forgets_state_of_expired_tracks(tmp_path):
    publisher, pipeline = build(tmp_path)
    run(pipeline, crossing_frames((40, 40, 85, 90)))

    later = crossing_frames((40,))[0].captured_at + timedelta(seconds=30)
    pipeline.sweep(later)

    assert pipeline._qualities == {}
    assert pipeline._motion_evidence == {}


def test_sweep_reports_an_incomplete_attempt(tmp_path):
    publisher, pipeline = build(tmp_path)
    run(pipeline, crossing_frames((40, 40, 85, 90)))

    later = crossing_frames((40,))[0].captured_at + timedelta(seconds=10)
    outcomes = pipeline.sweep(later)

    assert any(outcome.decision.action == "uncertain" for outcome in outcomes)
    assert publisher.pending() == []
