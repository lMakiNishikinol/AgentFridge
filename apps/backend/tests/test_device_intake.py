from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from io import BytesIO
from json import dumps

import pytest
from PIL import Image
from sqlalchemy import func, select

from app.core.security import token_digest
from app.devices.models import EdgeDevice, ReceivedEdgeEvent
from app.devices.worker import claim, finish, recover
from app.inventory.models import FoodLot, InventoryAdjustment
from app.jobs.models import Job, JobInvocation

pytestmark = pytest.mark.postgres
TOKEN = "test_device_credential_123456789123456"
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


def event_parts(event_id, direction="in"):
    data = BytesIO()
    Image.new("RGB", (12, 18), "red").save(data, "PNG")
    crop = data.getvalue()
    frame_id = "frame_1_crop"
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
        "source_frame_id": "frame_1",
        "source_width": 96,
        "source_height": 54,
        "source_sha256": "a" * 64,
        "source_digest_basis": "frame.image",
        "source_media_type": PTYPE,
        "crop_xyxy": [1, 2, 13, 20],
    }
    return manifest, source, crop


def post(client, event_id, direction="in", *, token=TOKEN, key=None, extra_crop=False):
    manifest, source, crop = event_parts(event_id, direction)
    files = [("files", (manifest["frames"][0]["frame_id"], crop, PTYPE))]
    if extra_crop:
        files += files
    return client.post(
        "/api/v1/food-events",
        headers={"Authorization": f"Bearer {token}", "Idempotency-Key": key or event_id},
        data={"metadata": dumps(manifest), "source": dumps(source)},
        files=files,
    )


def test_device_upload_rejects_unsupported_and_oversized_media(postgres_client, device):
    """413/415 must be interface errors here, not after the manifest is trusted."""
    client = postgres_client
    manifest, source, crop = event_parts("event_media")
    frame_id = manifest["frames"][0]["frame_id"]

    def upload(media_type, payload, key):
        return client.post(
            "/api/v1/food-events",
            headers={"Authorization": f"Bearer {TOKEN}", "Idempotency-Key": key},
            data={"metadata": dumps(manifest), "source": dumps(source)},
            files=[("files", (frame_id, payload, media_type))],
        )

    assert upload("image/bmp", crop, "media_bmp").status_code == 415
    assert upload("image/jpeg", crop, "media_mismatch").status_code == 415
    assert upload(PTYPE, crop + b"\0" * (5 * 1024 * 1024), "media_big").status_code == 413


def test_intake_concurrent_retry_single_crop_and_one_claim(postgres_client, database, device):
    client = postgres_client
    assert post(client, "bad", extra_crop=True).status_code == 422
    assert post(client, "bad", token="invalid").status_code == 401
    assert post(client, "bad", token="x" * 40).status_code == 403
    with ThreadPoolExecutor(max_workers=4) as threads:
        concurrent = list(threads.map(lambda _: post(client, "event_a"), range(4)))
    assert all(r.status_code == 202 for r in concurrent)
    first = concurrent[0].json()["data"]
    assert all(r.json()["data"] == first for r in concurrent)
    assert post(client, "event_a", "out").status_code == 409
    assert post(client, "event_b", key="event_a").status_code == 409
    assert post(client, "event_a", key="different").status_code == 409
    with database() as db:
        row = db.scalar(select(ReceivedEdgeEvent))
        assert row.crop == event_parts("event_a")[2]
        assert row.source["crop_xyxy"] == [1, 2, 13, 20]
        assert db.scalar(select(func.count()).select_from(Job)) == 1
    with ThreadPoolExecutor(max_workers=2) as threads:
        results = list(threads.map(lambda _: claim(database), range(2)))
    claimed = [row for row in results if row]
    assert [row.task_id for row in claimed] == [first["task_id"]]
    assert claimed[0].crop == event_parts("event_a")[2]
    with database.begin() as db:
        db.get(Job, first["task_id"]).lease_until = NOW - timedelta(days=1)
    assert claim(database) is None
    assert not finish(database, claimed[0], {}, state="waiting_user")
    with database() as db:
        job = db.get(Job, first["task_id"])
        assert job.attempt == 1 and job.error["code"] == "INITIAL_RESULT_UNKNOWN"


def test_manual_put_back_reuses_explicit_lot_and_preserves_facts(logged_in, database, device):
    client, session = logged_in
    assert "csrf_token" in session
    owner_headers = {"Origin": "http://localhost:5173", "X-CSRF-Token": session["csrf_token"]}

    def resolve(event_id, direction, lot_id=None):
        r = post(client, event_id, direction)
        assert r.status_code == 202, r.text
        claimed = claim(database)
        assert claimed.task_id == r.json()["data"]["task_id"]
        assert finish(
            database,
            claimed,
            {"outcome": {"state": "failed"}},
            state="failed",
            error={"code": "MODEL_UNCERTAIN", "message": "请人工核对"},
        )
        path = f"/api/v1/food-events/{event_id}"
        waiting = client.get(path).json()["data"]
        assert waiting["state"] == "waiting_user"
        assert (
            client.get(f"/api/v1/media/{waiting['images'][0]['media_ref']}").content == claimed.crop
        )
        payload = {
            "expected_event_version": 0,
            "direction": direction,
            "items": [
                {"lot_id": lot_id, "name": "苹果", "quantity": "1", "unit": "piece"},
            ],
        }
        headers = {**owner_headers, "Idempotency-Key": event_id}
        response = client.post(path + "/resolve", json=payload, headers=headers)
        assert response.status_code == 200, response.text
        resolved = response.json()["data"]
        assert resolved["event_version"] == 1
        assert (
            client.post(path + "/resolve", json=payload, headers=headers).json()["data"] == resolved
        )
        assert (
            client.post(
                path + "/resolve",
                json=payload,
                headers={
                    **headers,
                    "Idempotency-Key": f"new:{event_id}",
                },
            ).status_code
            == 409
        )
        return resolved["items"][0]["lot_id"]

    first = resolve("first", "in")
    second = resolve("second", "in")
    assert first != second
    with database.begin() as db:
        lot = db.get(FoodLot, first)
        lot.stored_at = NOW
        lot.expires_at = NOW + timedelta(days=7)
        lot.nutrition = {"source": "known"}
    assert resolve("out", "out", first) == first
    with database() as db:
        assert db.get(FoodLot, first).quantity == 0
    assert resolve("returned", "in", first) == first
    with database() as db:
        row = db.get(FoodLot, first)
        assert row.quantity == db.get(FoodLot, second).quantity == 1
        assert row.stored_at == NOW and row.expires_at == NOW + timedelta(days=7)
        assert row.nutrition == {"source": "known"}
        assert db.scalar(select(func.count()).select_from(InventoryAdjustment)) == 4


def test_lease_generation_and_restart_recovery(logged_in, database, device):
    """租约代次持久认领：重启恢复复用原 invocation/checkpoint，旧代次回执被拒绝。"""
    client, _ = logged_in
    assert post(client, "recover_a").status_code == 202
    first = claim(database)
    assert first.lease_generation == 1
    with database() as db:
        invocation = db.scalar(select(JobInvocation).where(JobInvocation.task_id == first.task_id))
        invocation_id = invocation.id
        checkpoint_id = invocation.checkpoint_id
        assert invocation.state == "claimed"

    with database.begin() as db:
        db.get(Job, first.task_id).lease_until = NOW - timedelta(days=1)
    assert recover(database) == 1
    with database() as db:
        assert db.get(Job, first.task_id).state == "queued"
        recovered = db.get(JobInvocation, invocation_id)
        assert recovered.state == "outcome_unknown"

    second = claim(database)
    assert (second.invocation_id, second.lease_generation) == (invocation_id, 2)
    with database() as db:
        assert db.get(JobInvocation, invocation_id).checkpoint_id == checkpoint_id
        assert db.get(Job, first.task_id).lease_generation == 2

    # 旧代次的结果不再采纳；当前代次可以写入。
    assert not finish(database, first, {}, state="waiting_user")
    assert finish(
        database,
        second,
        {"outcome": {"state": "failed"}},
        state="failed",
        error={"code": "MODEL_UNCERTAIN", "message": "请人工核对"},
    )
    with database() as db:
        job = db.get(Job, first.task_id)
        assert (job.state, job.attempt) == ("failed", 2)
        assert db.get(JobInvocation, invocation_id).state == "applied"

def test_food_events_list_scopes_filters_and_pages(postgres_client, logged_in, device):
    client = logged_in[0]
    assert post(postgres_client, "event_a").status_code == 202
    assert post(postgres_client, "event_b").status_code == 202

    response = client.get("/api/v1/food-events", params={"limit": 1})
    assert response.status_code == 200, response.text
    page = response.json()["data"]
    assert page["total"] == 2
    assert len(page["items"]) == 1
    assert page["items"][0]["event_id"] in {"event_a", "event_b"}
    assert page["items"][0]["state"] in {"queued", "recognizing", "waiting_user"}

    rest = client.get("/api/v1/food-events", params={"limit": 1, "offset": 1}).json()["data"]
    assert len(rest["items"]) == 1
    assert rest["items"][0]["event_id"] != page["items"][0]["event_id"]

    queued = client.get("/api/v1/food-events", params={"state": "queued"}).json()["data"]
    assert queued["total"] == 2
    assert all(item["state"] == "queued" for item in queued["items"])
