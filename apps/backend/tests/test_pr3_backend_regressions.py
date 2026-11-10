"""Permanent regressions for PR3 C01/C02, against migrated PostgreSQL and real HTTP."""

import httpx
import pytest
from sqlalchemy import update
from sqlalchemy.exc import DBAPIError

from app.inventory.models import FoodLot
from app.jobs.models import Job
from tests.conftest import ORIGIN
from tests.test_http_live import live_server as live_server

pytestmark = pytest.mark.postgres


def make_row(kind, household_id, value, suffix="probe"):
    if kind == "category":
        return FoodLot(
            id=f"lot_enum_{suffix}",
            household_id=household_id,
            name="未登记食品名称",
            category=value,
        )
    return Job(
        id=f"job_enum_{suffix}",
        household_id=household_id,
        request_id="req_enum_probe",
        kind="regression_probe",
        dedupe_key=f"enum_{suffix}",
        state=value,
    )


@pytest.mark.parametrize(
    "kind,value",
    [
        ("category", "FRESH"),
        ("category", "frésh"),
        ("category", "fresh "),
        ("state", "RUNNING"),
        ("state", "rúnning"),
        ("state", "running "),
    ],
)
def test_noncanonical_enum_insert_is_rejected(database, identities, kind, value):
    row = make_row(kind, identities["first"], value)
    with pytest.raises(DBAPIError) as error, database.begin() as db:
        db.add(row)
    assert error.value.orig.sqlstate == "23514"
    with database() as db:
        assert db.get(type(row), row.id) is None


@pytest.mark.parametrize(
    "kind,initial,invalid",
    [
        ("category", "fresh", "FRESH"),
        ("state", "queued", "RUNNING"),
    ],
)
def test_noncanonical_enum_update_rolls_back_and_remains_readable(
    logged_in, database, identities, kind, initial, invalid
):
    client, _ = logged_in
    row = make_row(kind, identities["first"], initial)
    with database.begin() as db:
        db.add(row)
    with pytest.raises(DBAPIError) as error, database.begin() as db:
        db.execute(update(type(row)).where(type(row).id == row.id).values({kind: invalid}))
    assert error.value.orig.sqlstate == "23514"
    with database() as db:
        assert getattr(db.get(type(row), row.id), kind) == initial
    path = "/api/v1/inventory" if kind == "category" else f"/api/v1/tasks/{row.id}"
    assert client.get(path).status_code == 200


@pytest.mark.parametrize(
    "kind,values",
    [
        ("category", ["fresh", "leftover", "snack", "unknown"]),
        ("state", ["queued", "running", "waiting_user", "retryable", "succeeded", "failed"]),
    ],
)
def test_all_canonical_enums_can_be_stored_and_returned(
    logged_in, database, identities, kind, values
):
    client, _ = logged_in
    rows = [make_row(kind, identities["first"], value, str(i)) for i, value in enumerate(values)]
    with database.begin() as db:
        db.add_all(rows)
    if kind == "category":
        response = client.get("/api/v1/inventory")
        assert response.status_code == 200
        assert {item["category"] for item in response.json()["data"]["items"]} == set(values)
    else:
        for row, value in zip(rows, values, strict=True):
            response = client.get(f"/api/v1/tasks/{row.id}")
            assert response.status_code == 200 and response.json()["data"]["state"] == value


@pytest.mark.parametrize("raw", [b"\xff", b"\xc3\xa9", b"ascii-but-wrong"])
def test_invalid_csrf_header_is_403_and_does_not_revoke_session(logged_in, raw):
    client, data = logged_in
    response = client.post(
        "/api/v1/session/logout",
        headers=[(b"Origin", ORIGIN.encode()), (b"X-CSRF-Token", raw)],
    )
    assert response.status_code == 403
    body = response.json()
    assert body["ok"] is False and body["data"] is None
    assert body["error"]["code"] == "FORBIDDEN"
    assert body["request_id"] == response.headers["x-request-id"]
    assert client.get("/api/v1/session").status_code == 200
    assert (
        client.post(
            "/api/v1/session/logout",
            headers={"Origin": ORIGIN, "X-CSRF-Token": data["csrf_token"]},
        ).status_code
        == 200
    )


def test_non_ascii_csrf_over_tcp_preserves_session_until_valid_logout(live_server, credentials):
    with httpx.Client(base_url=live_server, timeout=5) as client:
        response = client.post(
            "/api/v1/session",
            headers={"Origin": ORIGIN},
            json={"account": "alice", "password": credentials[0]},
        )
        assert response.status_code == 201
        csrf_token = response.json()["data"]["csrf_token"]
        for raw in (b"\xff", b"\xc3\xa9"):
            response = client.post(
                "/api/v1/session/logout",
                headers=[(b"Origin", ORIGIN.encode()), (b"X-CSRF-Token", raw)],
            )
            assert response.status_code == 403
            assert response.json()["error"]["code"] == "FORBIDDEN"
            assert client.get("/api/v1/session").status_code == 200
        assert (
            client.post(
                "/api/v1/session/logout", headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_token}
            ).status_code
            == 200
        )
        assert client.get("/api/v1/session").status_code == 401
