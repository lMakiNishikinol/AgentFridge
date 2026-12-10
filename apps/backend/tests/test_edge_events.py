"""真实设备事件接收端：同事务落库、幂等回执、摘要与版本守卫、补录后迟到识图。

这些用例只对隔离的 ``_test`` 库运行（仓库 conftest 约定），不连开发库或生产库。
"""

from datetime import UTC, datetime
from hashlib import sha256
from io import BytesIO
from json import dumps

import pytest
from PIL import Image
from sqlalchemy import func, select

from app.core.security import token_digest
from app.devices.models import EdgeDevice, ReceivedEdgeEvent, ReceivedEdgeFrame
from app.devices.worker import accepts_result, claim, finish
from app.jobs.models import Job
from app.media.models import EdgeEventMedia

pytestmark = pytest.mark.postgres

TOKEN = "test_device_credential_123456789123456"
ORIGIN = "http://localhost:5173"
NOW = datetime(2026, 11, 18, 12, tzinfo=UTC)
PTYPE = "image/png"


@pytest.fixture
def device(database, identities):
    with database.begin() as db:
        db.add(
            EdgeDevice(
                id="camera_1", household_id=identities["first"], token_digest=token_digest(TOKEN)
            )
        )


def parts(event_id, direction="in"):
    data = BytesIO()
    Image.new("RGB", (12, 18), "red").save(data, "PNG")
    crop = data.getvalue()
    frame_id = f"{event_id}_crop"
    stamp = NOW.isoformat()
    zones = ["outside", "gate", "inside"]
    manifest = {
        "event_id": event_id,
        "occurred_at": stamp,
        "direction": direction,
        "direction_state": "confirmed",
        "evidence": {"motion_observed": True, "zones": zones if direction == "in" else zones[::-1]},
        "frames": [
            {
                "frame_id": frame_id,
                "captured_at": stamp,
                "width": 12,
                "height": 18,
                "media_type": PTYPE,
                "byte_size": len(crop),
                "sha256": sha256(crop).hexdigest(),
            }
        ],
    }
    source = {
        "event_id": event_id,
        "crop_frame_id": frame_id,
        "captured_at": stamp,
        "source_frame_id": f"{event_id}_source",
        "source_width": 96,
        "source_height": 54,
        "source_sha256": "a" * 64,
        "source_digest_basis": "frame.image",
        "source_media_type": PTYPE,
        "crop_xyxy": [1, 2, 13, 20],
    }
    return manifest, source, crop


def upload(
    client,
    event_id,
    *,
    direction="in",
    observed_event_version=0,
    manifest=None,
    source=None,
    crop=None,
    key=None,
):
    declared, provenance, body = parts(event_id, direction)
    declared = manifest or declared
    provenance = source or provenance
    body = crop if crop is not None else body
    files = [("files", (declared["frames"][0]["frame_id"], body, PTYPE))]
    return client.post(
        "/api/v1/food-events",
        headers={
            "Authorization": f"Bearer {TOKEN}",
            "Idempotency-Key": key or event_id,
            "Origin": ORIGIN,
        },
        data={
            "metadata": dumps(declared),
            "source": dumps(provenance),
            "observed_event_version": str(observed_event_version),
        },
        files=files,
    )


def counts(database):
    with database() as db:
        return (
            db.scalar(select(func.count()).select_from(ReceivedEdgeEvent)),
            db.scalar(select(func.count()).select_from(ReceivedEdgeFrame)),
            db.scalar(select(func.count()).select_from(EdgeEventMedia)),
            db.scalar(select(func.count()).select_from(Job)),
        )


def resolve_headers(session, event_id):
    return {"Origin": ORIGIN, "X-CSRF-Token": session["csrf_token"], "Idempotency-Key": event_id}


def resolve(client, session, event_id, version=0, direction="in"):
    return client.post(
        f"/api/v1/food-events/{event_id}/resolve",
        headers=resolve_headers(session, event_id),
        json={
            "expected_event_version": version,
            "direction": direction,
            "items": [
                {"lot_id": None, "name": "苹果", "quantity": "1", "unit": "piece"},
            ],
        },
    )


def test_upload_persists_event_frame_media_and_job_together(logged_in, database, device):
    """一次受理在同一事务里写入事件、原始帧引用、媒体记录与持久任务。"""
    client, _ = logged_in
    response = upload(client, "event_ok")
    assert response.status_code == 202, response.text
    receipt = response.json()["data"]
    _, _, crop = parts("event_ok")
    assert receipt["event_version"] == 0 and receipt["state"] == "queued"

    with database() as db:
        event = db.scalar(select(ReceivedEdgeEvent))
        frame = db.scalar(select(ReceivedEdgeFrame))
        media = db.scalar(select(EdgeEventMedia))
        job = db.get(Job, receipt["task_id"])
        assert event.event_id == "event_ok" and event.event_version == 0
        assert event.task_id == job.id and job.state == "queued"
        assert event.crop == crop and sha256(event.crop).hexdigest() == frame.sha256
        assert frame.receipt_id == event.id and frame.frame_id == "event_ok_crop"
        assert (frame.width, frame.height, frame.byte_size) == (12, 18, len(crop))
        assert media.receipt_id == event.id and media.digest == frame.sha256
        assert media.media_type == PTYPE and media.byte_size == len(crop)

        detail = client.get("/api/v1/food-events/event_ok").json()["data"]
        image = detail["images"][0]
        assert image["media_ref"] == media.id and image["sha256"] == frame.sha256
        assert client.get(f"/api/v1/media/{image['media_ref']}").content == crop


def test_duplicate_upload_is_idempotent_and_returns_same_receipt(logged_in, database, device):
    """同一 event_id + 版本重发只生效一次，并返回同一回执。"""
    client, _ = logged_in
    first = upload(client, "event_dup")
    assert first.status_code == 202, first.text
    assert counts(database) == (1, 1, 1, 1)

    for _ in range(3):
        again = upload(client, "event_dup")
        assert again.status_code == 202, again.text
        assert again.json()["data"] == first.json()["data"]
    assert counts(database) == (1, 1, 1, 1)

    # 同一幂等键换成不同方向：内容不同，不能复用回执。
    conflict = upload(client, "event_dup", direction="out")
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    assert counts(database) == (1, 1, 1, 1)


def test_sha256_or_declared_size_mismatch_is_rejected_without_persisting(
    logged_in, database, device
):
    """清单摘要或尺寸与真实字节不符时拒绝，且不留下事件、帧、媒体或任务。"""
    client, _ = logged_in
    _, _, crop = parts("event_bad")

    bad_digest, source, _ = parts("event_bad")
    bad_digest["frames"][0]["sha256"] = "0" * 64
    response = upload(client, "event_bad", manifest=bad_digest, source=source, crop=crop)
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"

    bad_size, source, _ = parts("event_bad")
    bad_size["frames"][0]["width"] = 20
    response = upload(client, "event_bad", manifest=bad_size, source=source, crop=crop)
    assert response.status_code == 422, response.text

    # 字节与清单都对不上真实图片：按格式错误拒绝，不落库。
    response = upload(client, "event_bad", crop=b"not-an-image")
    assert response.status_code in (415, 422), response.text
    assert counts(database) == (0, 0, 0, 0)


def test_stale_observed_version_is_rejected_after_manual_resolution(logged_in, database, device):
    """人工补录写回版本 1 后，设备沿用旧版本重发不会被再次受理。"""
    client, session = logged_in
    assert upload(client, "event_versioned").status_code == 202
    claimed = claim(database)
    assert claimed is not None and claimed.event_version == 0
    assert finish(
        database,
        claimed,
        {"outcome": {"state": "failed"}},
        state="failed",
        error={"code": "MODEL_UNCERTAIN", "message": "请人工核对"},
    )
    resolved = resolve(client, session, "event_versioned")
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["data"]["event_version"] == 1
    assert counts(database) == (1, 1, 1, 1)

    stale = upload(client, "event_versioned", observed_event_version=0)
    assert stale.status_code == 409, stale.text
    assert stale.json()["error"]["code"] == "VERSION_CONFLICT"
    assert stale.json()["error"]["details"]["current_version"] == 1

    # 冒用新版本重发同样不是“初始入库”，不能拿到 queued 回执伪装成功。
    replay = upload(client, "event_versioned", observed_event_version=1)
    assert replay.status_code == 409, replay.text
    assert counts(database) == (1, 1, 1, 1)


def test_late_recognition_after_manual_resolution_is_rejected(logged_in, database, device):
    """补录完成后，迟到的识图结果不能覆盖已确认事件。"""
    client, session = logged_in
    assert upload(client, "event_late").status_code == 202
    claimed = claim(database)
    assert claimed is not None
    failed_result = {"outcome": {"state": "failed"}}
    assert finish(
        database,
        claimed,
        failed_result,
        state="failed",
        error={"code": "MODEL_UNCERTAIN", "message": "请人工核对"},
    )
    assert resolve(client, session, "event_late").status_code == 200

    late = {"vision_result": {"response": {"items": [{"name": "迟到识图", "quantity": "9"}]}}}
    assert not finish(database, claimed, late, state="waiting_user")
    with database() as db:
        event = db.scalar(select(ReceivedEdgeEvent))
        job = db.get(Job, claimed.task_id)
        assert event.event_version == 1 and event.resolution is not None
        assert event.processing_result == failed_result
        assert job.state == "succeeded"
        # 租约内竞态的判据：版本/补录守卫本身就会拒绝，不依赖租约先后。
        assert not accepts_result(event, event_version=claimed.event_version)


def test_notification_is_post_commit_and_failures_are_explicit(
    logged_in, database, device, monkeypatch
):
    """SSE 推送发生在提交之后；推送不可用时返回明确错误，而不是假成功。"""
    client, _ = logged_in
    seen = []

    def spy():
        # 推送时事务必须已提交：另开连接就能读到刚受理的事件。
        with database() as db:
            seen.append(db.scalar(select(func.count()).select_from(ReceivedEdgeEvent)))

    monkeypatch.setattr(client.app.state.updates_notifier, "notify", spy)
    assert upload(client, "event_notify").status_code == 202
    assert seen == [1]

    def broken():
        raise RuntimeError("SSE 通道不可用，无法推送已提交的变更")

    monkeypatch.setattr(client.app.state.updates_notifier, "notify", broken)
    failed = upload(client, "event_notify_fail")
    assert failed.status_code == 503, failed.text
    assert failed.json()["error"]["code"] == "UPSTREAM_UNAVAILABLE"
    with database() as db:
        assert (
            db.scalar(
                select(func.count())
                .select_from(ReceivedEdgeEvent)
                .where(ReceivedEdgeEvent.event_id == "event_notify_fail")
            )
            == 1
        )
