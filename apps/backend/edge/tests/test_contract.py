"""Contract projection and byte-level verification."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from edge import contract
from edge.contract import (
    ContractViolation,
    EventMaterial,
    build_metadata,
    sniff_image,
    validate_files,
    validate_local,
    validate_metadata,
    validate_packet,
)
from edge.synthetic import make_jpeg, make_png, make_webp_vp8l

T0 = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

DETECTION = {
    "box": {"x1": 0.4, "y1": 0.3, "x2": 0.6, "y2": 0.8},
    "class_id": 39,
    "detector_label": "bottle",
    "confidence": 0.82,
    "track_id": "trk_1",
}


def detection_payload() -> dict:
    """Fresh copy per test: mutations must never leak into shared fixtures."""
    return json.loads(json.dumps(DETECTION))


def material(**overrides) -> EventMaterial:
    data = dict(
        event_id="evt_20260101T120000_abcd1234",
        occurred_at=T0,
        direction="in",
        direction_state="confirmed",
        zones=("outside", "gate", "inside"),
        motion_observed=True,
        detector_version="yolov8n-416-onnx",
        tracker_version="iou-v1",
        crop_frame_id="f_0001_crop",
        crop_captured_at=T0,
        crop_width=40,
        crop_height=60,
        crop=make_png(40, 60),
        origin_frame_id="f_0001",
        origin_captured_at=T0,
        origin_width=320,
        origin_height=180,
        origin=make_png(320, 180),
        detections=(detection_payload(),),
        media_type="image/png",
    )
    data.update(overrides)
    return EventMaterial(**data)


def files_for(metadata: dict) -> list[tuple[str, bytes, str]]:
    originals = {"f_0001_crop": make_png(40, 60), "f_0001": make_png(320, 180)}
    return [(frame["frame_id"], originals[frame["frame_id"]], frame["media_type"]) for frame in metadata["frames"]]


def test_two_frame_projection_keeps_detections_on_the_origin_frame():
    metadata = build_metadata(material())

    assert [frame["frame_id"] for frame in metadata["frames"]] == ["f_0001_crop", "f_0001"]
    assert metadata["frames"][0]["detections"] == []
    assert metadata["frames"][1]["detections"] == [DETECTION]
    assert validate_packet(metadata, files_for(metadata)) == "strict"


def test_crop_only_projection_is_still_legal():
    metadata = build_metadata(
        material(
            origin=None,
            origin_frame_id=None,
            origin_captured_at=None,
            origin_width=None,
            origin_height=None,
            detections=(),
        )
    )

    assert len(metadata["frames"]) == 1
    assert validate_packet(metadata, [(("f_0001_crop"), make_png(40, 60), "image/png")]) == "strict"


def test_byte_size_and_digest_are_recomputed_from_bytes():
    metadata = build_metadata(material())
    files = files_for(metadata)

    tampered = [(frame_id, payload + b"x", media) for frame_id, payload, media in files]
    with pytest.raises(ContractViolation, match="byte_size"):
        validate_files(metadata, tampered)

    same_size = [(frame_id, payload[:-1] + b"\x00", media) if frame_id == "f_0001_crop" else (frame_id, payload, media) for frame_id, payload, media in files]
    with pytest.raises(ContractViolation, match="sha256"):
        validate_files(metadata, same_size)


def test_declared_media_type_must_match_real_bytes():
    metadata = build_metadata(material())
    files = [(frame_id, payload, "image/jpeg" if frame_id == "f_0001_crop" else media) for frame_id, payload, media in files_for(metadata)]

    with pytest.raises(ContractViolation, match="media_type"):
        validate_files(metadata, files)


def test_declared_dimensions_must_match_real_bytes():
    metadata = build_metadata(material(crop_width=41))

    with pytest.raises(ContractViolation, match="尺寸"):
        validate_files(metadata, files_for(build_metadata(material())))


def test_ambiguous_direction_must_match_ambiguous_state():
    metadata = build_metadata(material(direction="ambiguous", direction_state="confirmed"))

    with pytest.raises(ContractViolation):
        validate_metadata(metadata)


def test_unknown_fields_are_rejected_in_both_modes():
    metadata = build_metadata(material())
    metadata["household_id"] = "hh_1"

    with pytest.raises(ContractViolation):
        validate_local(metadata)
    with pytest.raises(ContractViolation):
        validate_metadata(metadata)


def test_ids_frames_and_boxes_are_bounded():
    metadata = build_metadata(material())
    metadata["event_id"] = "evt/1"
    with pytest.raises(ContractViolation, match="ID"):
        validate_local(metadata)

    metadata = build_metadata(material())
    metadata["frames"].append(dict(metadata["frames"][0]))
    with pytest.raises(ContractViolation, match="唯一"):
        validate_local(metadata)

    metadata = build_metadata(material())
    metadata["frames"][1]["detections"][0]["box"]["x2"] = 1.4
    with pytest.raises(ContractViolation, match="box.x2"):
        validate_local(metadata)


def test_frame_limits_and_byte_cap():
    metadata = build_metadata(material())
    metadata["frames"][0]["byte_size"] = 5 * 1024 * 1024 + 1
    with pytest.raises(ContractViolation, match="byte_size"):
        validate_local(metadata)

    metadata = build_metadata(material())
    third = dict(metadata["frames"][0])
    third["frame_id"] = "f_extra"
    metadata["frames"] = [metadata["frames"][0], metadata["frames"][1], third, dict(third, frame_id="f_more")]
    with pytest.raises(ContractViolation, match="1—3"):
        validate_local(metadata)


def test_strict_mode_present_and_local_mode_reachable(monkeypatch):
    assert contract.strict_available() is True
    metadata = build_metadata(material())
    assert validate_metadata(metadata) == "strict"

    monkeypatch.setattr(contract, "_SharedMetadata", None)
    assert contract.strict_available() is False
    assert validate_metadata(metadata) == "local"
    metadata["event_id"] = "bad id"
    with pytest.raises(ContractViolation):
        validate_metadata(metadata)


def test_sniffer_reads_all_supported_containers():
    assert sniff_image(make_png(12, 34)) == ("image/png", 12, 34)
    assert sniff_image(make_jpeg(640, 480)) == ("image/jpeg", 640, 480)
    assert sniff_image(make_webp_vp8l(300, 200)) == ("image/webp", 300, 200)

    with pytest.raises(ContractViolation, match="无法识别"):
        sniff_image(b"not an image at all")


MUTATIONS = {
    "unknown_field": lambda meta: meta.__setitem__("household_id", "hh_1"),
    "bad_event_id": lambda meta: meta.__setitem__("event_id", "evt/1"),
    "naive_time": lambda meta: meta.__setitem__("occurred_at", "2026-01-01T12:00:00"),
    "direction_mismatch": lambda meta: meta.__setitem__("direction", "ambiguous"),
    "box_out_of_range": lambda meta: meta["frames"][1]["detections"][0]["box"].__setitem__(
        "x2", 1.5
    ),
    "byte_size_too_big": lambda meta: meta["frames"][0].__setitem__(
        "byte_size", 5 * 1024 * 1024 + 1
    ),
    "media_type_invalid": lambda meta: meta["frames"][0].__setitem__(
        "media_type", "image/gif"
    ),
    "duplicate_frame_id": lambda meta: meta["frames"][1].__setitem__(
        "frame_id", meta["frames"][0]["frame_id"]
    ),
    "class_id_negative": lambda meta: meta["frames"][1]["detections"][0].__setitem__(
        "class_id", -1
    ),
    "odd_track_id": lambda meta: meta["frames"][1]["detections"][0].__setitem__(
        "track_id", "trk id"
    ),
}


@pytest.mark.parametrize("case", sorted(MUTATIONS))
def test_strict_and_local_validators_agree(case):
    """Both validators must reject the same malformed packets."""
    strict_meta = build_metadata(material())
    local_meta = build_metadata(material())
    MUTATIONS[case](strict_meta)
    MUTATIONS[case](local_meta)

    with pytest.raises(ContractViolation):
        validate_metadata(strict_meta)

    with pytest.raises(ContractViolation):
        validate_local(local_meta)


def test_documented_divergence_confidence_type():
    """Known divergence: pydantic coerces "0.9" to 0.9, the local validator does not.

    Recorded instead of silently relied upon: the producer emits native floats,
    so this only matters for hand-written packets.
    """
    metadata = build_metadata(material())
    metadata["frames"][1]["detections"][0]["confidence"] = "0.9"

    if contract.strict_available():
        assert validate_metadata(metadata) == "strict"
    with pytest.raises(ContractViolation, match="confidence"):
        validate_local(metadata)
