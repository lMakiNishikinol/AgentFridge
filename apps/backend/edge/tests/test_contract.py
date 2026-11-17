"""Contract projection and byte-level verification."""

from __future__ import annotations

import json

import pytest

from edge import contract
from edge.contract import (
    ContractViolation,
    build_metadata,
    sniff_image,
    validate_files,
    validate_local,
    validate_metadata,
    validate_packet,
)
from edge.synthetic import make_jpeg, make_png, make_webp_vp8l
from support import event_material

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


def files_for(metadata: dict) -> list[tuple[str, bytes, str]]:
    frame = metadata["frames"][0]
    return [(frame["frame_id"], make_png(40, 60), frame["media_type"])]


def test_single_frame_projection_keeps_original_detections_in_source():
    material = event_material(detections=(detection_payload(),))
    metadata = build_metadata(material)
    assert [frame["frame_id"] for frame in metadata["frames"]] == ["f_0001_crop"]
    assert metadata["frames"][0]["detections"] == []
    assert material.source_record()["detections"] == [DETECTION]
    assert validate_packet(metadata, files_for(metadata)) == "strict"


@pytest.mark.parametrize("extra_count", [0, 2])
def test_strict_and_local_require_exactly_one_frame(extra_count):
    metadata = build_metadata(event_material())
    metadata["frames"] = [dict(metadata["frames"][0], frame_id=f"f_{i}") for i in range(extra_count)]
    for validator in (validate_local, validate_metadata):
        with pytest.raises(ContractViolation, match="恰好"):
            validator(metadata)


def test_byte_size_and_digest_are_recomputed_from_bytes():
    metadata = build_metadata(event_material())
    files = files_for(metadata)

    tampered = [(frame_id, payload + b"x", media) for frame_id, payload, media in files]
    with pytest.raises(ContractViolation, match="byte_size"):
        validate_files(metadata, tampered)

    same_size = [(frame_id, payload[:-1] + b"\x00", media) if frame_id == "f_0001_crop" else (frame_id, payload, media) for frame_id, payload, media in files]
    with pytest.raises(ContractViolation, match="sha256"):
        validate_files(metadata, same_size)


def test_declared_media_type_must_match_real_bytes():
    metadata = build_metadata(event_material())
    files = [(frame_id, payload, "image/jpeg" if frame_id == "f_0001_crop" else media) for frame_id, payload, media in files_for(metadata)]

    with pytest.raises(ContractViolation, match="media_type"):
        validate_files(metadata, files)


def test_declared_dimensions_must_match_real_bytes():
    metadata = build_metadata(event_material(crop_width=41))

    with pytest.raises(ContractViolation, match="尺寸"):
        validate_files(metadata, files_for(build_metadata(event_material())))


def test_ambiguous_direction_must_match_ambiguous_state():
    metadata = build_metadata(event_material(direction="ambiguous", direction_state="confirmed"))

    with pytest.raises(ContractViolation):
        validate_metadata(metadata)


def test_unknown_fields_are_rejected_in_both_modes():
    metadata = build_metadata(event_material())
    metadata["household_id"] = "hh_1"

    with pytest.raises(ContractViolation):
        validate_local(metadata)
    with pytest.raises(ContractViolation):
        validate_metadata(metadata)


def test_ids_frames_and_boxes_are_bounded():
    metadata = build_metadata(event_material())
    metadata["event_id"] = "evt/1"
    with pytest.raises(ContractViolation, match="ID"):
        validate_local(metadata)

    metadata = build_metadata(event_material())
    metadata["frames"].append(dict(metadata["frames"][0]))
    with pytest.raises(ContractViolation, match="恰好"):
        validate_local(metadata)

    metadata = build_metadata(event_material())
    metadata["frames"][0]["detections"] = [detection_payload()]
    metadata["frames"][0]["detections"][0]["box"]["x2"] = 1.4
    with pytest.raises(ContractViolation, match="box.x2"):
        validate_local(metadata)


def test_frame_limits_and_byte_cap():
    metadata = build_metadata(event_material())
    metadata["frames"][0]["byte_size"] = 5 * 1024 * 1024 + 1
    with pytest.raises(ContractViolation, match="byte_size"):
        validate_local(metadata)

    metadata = build_metadata(event_material())


def test_strict_mode_present_and_local_mode_reachable(monkeypatch):
    assert contract.strict_available() is True
    metadata = build_metadata(event_material())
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
    "box_out_of_range": lambda meta: meta["frames"][0]["detections"][0]["box"].__setitem__(
        "x2", 1.5
    ),
    "byte_size_too_big": lambda meta: meta["frames"][0].__setitem__(
        "byte_size", 5 * 1024 * 1024 + 1
    ),
    "media_type_invalid": lambda meta: meta["frames"][0].__setitem__(
        "media_type", "image/gif"
    ),
    "class_id_negative": lambda meta: meta["frames"][0]["detections"][0].__setitem__(
        "class_id", -1
    ),
    "odd_track_id": lambda meta: meta["frames"][0]["detections"][0].__setitem__(
        "track_id", "trk id"
    ),
}


@pytest.mark.parametrize("case", sorted(MUTATIONS))
def test_strict_and_local_validators_agree(case):
    """Both validators must reject the same malformed packets."""
    strict_meta = build_metadata(event_material())
    local_meta = build_metadata(event_material())
    for metadata in (strict_meta, local_meta):
        metadata["frames"][0]["detections"] = [detection_payload()]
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
    metadata = build_metadata(event_material())
    metadata["frames"][0]["detections"] = [dict(detection_payload(), confidence="0.9")]

    if contract.strict_available():
        assert validate_metadata(metadata) == "strict"
    with pytest.raises(ContractViolation, match="confidence"):
        validate_local(metadata)
