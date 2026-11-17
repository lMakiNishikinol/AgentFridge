"""Atomic publication, outbox bookkeeping and capacity limits."""

from __future__ import annotations

import json
import shutil

import pytest

import edge.publish as publish_module
from edge.contract import ContractViolation, sha256_hex
from edge.config import PublishConfig
from edge.publish import DuplicateEvent, Publisher, QueueFull, verify_packet_dir
from support import event_material


def publisher(tmp_path, **overrides) -> Publisher:
    config = PublishConfig(data_dir=str(tmp_path / "data"), **overrides)
    instance = Publisher(config)
    instance.ensure_layout()
    return instance


def test_publish_writes_files_and_queue_row(tmp_path):
    instance = publisher(tmp_path)
    result = instance.publish(event_material(), source={"track_id": "trk_1"})

    assert result.contract_mode == "strict"
    assert (result.path / "metadata.json").is_file()
    assert (result.path / "f_0001_crop.png").is_file()
    assert sorted(path.name for path in result.path.iterdir()) == [
        "f_0001_crop.png", "metadata.json", "source.json",
    ]
    assert (result.path / "source.json").is_file()
    assert [row["event_id"] for row in instance.pending()] == [result.event_id]
    assert instance.verify(result.event_id) == "strict"

    metadata = json.loads((result.path / "metadata.json").read_text(encoding="utf-8"))
    source = json.loads((result.path / "source.json").read_text(encoding="utf-8"))
    assert len(metadata["frames"]) == 1
    assert metadata["frames"][0]["detections"] == []
    assert source["detections"][0]["class_id"] == 39
    assert source["extras"]["track_id"] == "trk_1"
    assert source["source_frame_id"] == "f_0001"
    assert (source["source_width"], source["source_height"]) == (320, 180)
    assert source["source_sha256"] == sha256_hex(event_material().source_frame.image)
    assert source["crop_xyxy"] == [140, 60, 180, 120]
    assert source["contract_mode"] == "strict"


def test_duplicate_event_id_is_refused(tmp_path):
    instance = publisher(tmp_path)
    material = event_material()
    instance.publish(material)

    with pytest.raises(DuplicateEvent):
        instance.publish(material)


def test_queue_budget_is_enforced_before_writing(tmp_path):
    instance = publisher(tmp_path)
    instance.pending_bytes = lambda: 10**12  # type: ignore[method-assign]

    with pytest.raises(QueueFull):
        instance.publish(event_material())
    assert list((tmp_path / "data" / "events").iterdir()) == []


def test_inspection_rejects_extra_image_and_incorrect_crop_mapping(tmp_path):
    instance = publisher(tmp_path)
    result = instance.publish(event_material())
    extra = result.path / "f_0001.png"
    extra.write_bytes(event_material().source_frame.image)
    with pytest.raises(ContractViolation, match="FRAME_SET_MISMATCH"):
        verify_packet_dir(result.path)

    extra.unlink()
    source_path = result.path / "source.json"
    source = json.loads(source_path.read_text(encoding="utf-8"))
    source["crop_xyxy"][2] += 1
    source_path.write_text(json.dumps(source), encoding="utf-8")
    with pytest.raises(ContractViolation, match="裁剪坐标与图片尺寸"):
        verify_packet_dir(result.path)


def test_failed_write_leaves_no_packet_and_no_queue_row(tmp_path, monkeypatch):
    instance = publisher(tmp_path)

    def boom(path, text):
        raise OSError("disk full")

    monkeypatch.setattr(publish_module, "_write_text", boom)
    with pytest.raises(OSError):
        instance.publish(event_material())

    events = tmp_path / "data" / "events"
    assert list(events.iterdir()) == []
    assert instance.pending() == []
    assert [p for p in (tmp_path / "data").iterdir() if p.name.startswith(".tmp-")] == []


def test_cleanup_removes_stale_temp_dirs(tmp_path):
    instance = publisher(tmp_path)
    stale = tmp_path / "data" / ".tmp-deadbeef"
    stale.mkdir()
    (stale / "half.bin").write_bytes(b"x")

    assert instance.ensure_layout() == 1
    assert not stale.exists()


def test_outbox_state_transitions(tmp_path):
    instance = publisher(tmp_path)
    result = instance.publish(event_material())

    instance.mark_attempt(result.event_id, "timeout")
    row = instance.pending()[0]
    assert row["attempts"] == 1 and row["last_error"] == "timeout"

    instance.mark_acked(result.event_id)
    assert instance.pending() == []


def test_verify_detects_tampering(tmp_path):
    instance = publisher(tmp_path)
    result = instance.publish(event_material())

    crop = result.path / "f_0001_crop.png"
    crop.write_bytes(crop.read_bytes() + b"x")

    with pytest.raises(Exception, match="byte_size|sha256"):
        verify_packet_dir(result.path)


def test_verify_rejects_a_packet_with_missing_files(tmp_path):
    instance = publisher(tmp_path)
    result = instance.publish(event_material())
    (result.path / "f_0001_crop.png").unlink()

    with pytest.raises(ContractViolation, match="FRAME_SET_MISMATCH"):
        verify_packet_dir(result.path)


def test_reconcile_requeues_an_orphan_packet(tmp_path):
    instance = publisher(tmp_path)
    result = instance.publish(event_material())
    with instance._connect() as connection:
        connection.execute("DELETE FROM outbox")
    assert instance.pending() == []

    assert instance.reconcile() == 1
    assert [row["event_id"] for row in instance.pending()] == [result.event_id]
    assert instance.reconcile() == 0


def test_prune_acked_keeps_the_retention_limit(tmp_path):
    instance = publisher(tmp_path, keep_acked_events=2)
    ids = []
    for index in range(4):
        material = event_material(event_id=f"evt_20260101T12000{index}_abcdef01")
        ids.append(instance.publish(material).event_id)
    for event_id in ids:
        instance.mark_acked(event_id)

    assert instance.prune_acked() == 2
    remaining = {entry.name for entry in (tmp_path / "data" / "events").iterdir()}
    assert len(remaining) == 2
    assert remaining <= set(ids)


def test_preserve_failed_keeps_the_bytes(tmp_path):
    instance = publisher(tmp_path)
    preserved = instance.preserve_failed(event_material(), reason="contract exploded")

    assert preserved is not None
    assert (preserved / "failure.json").is_file()
    assert any(item.suffix == ".png" for item in preserved.iterdir())
    assert instance.pending() == []


def test_reconcile_marks_a_row_without_a_packet_as_failed(tmp_path):
    instance = publisher(tmp_path)
    result = instance.publish(event_material())
    shutil.rmtree(result.path)

    assert instance.reconcile() == 0
    states = {row["event_id"]: row["state"] for row in instance._all_rows()}
    assert states[result.event_id] == "failed"
    assert instance.pending() == []


def test_reconcile_fails_a_pending_row_whose_bytes_were_corrupted(tmp_path):
    instance = publisher(tmp_path)
    result = instance.publish(event_material())
    (result.path / "f_0001_crop.png").write_bytes(b"not a png")

    instance.reconcile()

    states = {row["event_id"]: row["state"] for row in instance._all_rows()}
    assert states[result.event_id] == "failed"
    assert instance.pending() == []


def test_reconcile_moves_a_failed_packet_out_of_the_queue(tmp_path):
    instance = publisher(tmp_path)
    result = instance.publish(event_material())
    instance.mark_attempt(result.event_id, "boom")
    with instance._connect() as connection:
        connection.execute(
            "UPDATE outbox SET state = 'failed' WHERE event_id = ?", (result.event_id,)
        )

    instance.reconcile()

    assert not (tmp_path / "data" / "events" / result.event_id).exists()
    assert (tmp_path / "data" / "failed" / result.event_id).is_dir()


def test_reconcile_quarantines_an_unreadable_orphan(tmp_path):
    instance = publisher(tmp_path)
    broken = tmp_path / "data" / "events" / "evt_broken_packet"
    broken.mkdir(parents=True)
    (broken / "metadata.json").write_text("{not json", encoding="utf-8")

    assert instance.reconcile() == 0
    assert not broken.exists()
    assert (tmp_path / "data" / "failed" / "evt_broken_packet.invalid").is_dir()


def test_reconcile_refuses_an_invalid_orphan_packet(tmp_path):
    instance = publisher(tmp_path)
    result = instance.publish(event_material())
    with instance._connect() as connection:
        connection.execute("DELETE FROM outbox")
    (result.path / "f_0001_crop.png").unlink()

    assert instance.reconcile() == 0
    assert instance.pending() == []


def test_pending_bytes_uses_the_cached_column(tmp_path, monkeypatch):
    instance = publisher(tmp_path)
    result = instance.publish(event_material())
    cached = instance.pending_bytes()

    assert cached > 0
    # A cached counter must not walk the queue on every publish.
    monkeypatch.setattr(
        publish_module, "_dir_bytes", lambda path: (_ for _ in ()).throw(AssertionError("scanned"))
    )
    assert instance.pending_bytes() == cached


def test_candidates_and_failed_directories_are_bounded(tmp_path):
    instance = publisher(tmp_path, keep_candidates=1, keep_failed_packets=1)
    for index in range(3):
        material = event_material(event_id=f"evt_20260101T12000{index}_abcdef01")
        instance.write_candidate(material, reason="motion_only")
        instance.preserve_failed(material, reason="boom")

    assert len(instance.prune_candidates()) == 2
    assert len(instance.prune_failed()) == 2
    assert len(list((tmp_path / "data" / "candidates").iterdir())) == 1
    assert len(list((tmp_path / "data" / "failed").iterdir())) == 1
