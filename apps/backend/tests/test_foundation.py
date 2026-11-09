import json
import logging
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.logging import JsonFormatter
from app.db.base import UTCDateTime
from app.inventory.schemas import InventoryItem
from app.inventory.service import decode_cursor, encode_cursor
from app.jobs.updates import changed_events
from tests.conftest import ORIGIN


def test_required_database_config_and_errors_hide_secrets():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, database_url="sqlite:///wrong.db")
    secret = "private-password-value"
    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None, database_url=f"invalid://{secret}")
    assert secret not in str(error.value)


@pytest.mark.parametrize(
    "overrides",
    [
        {"allowed_origins": ["*"]},
        {"allowed_origins": ["http://localhost:5173/"]},
        {"allowed_hosts": ["*"]},
        {"env": "production", "cookie_secure": False},
        {"env": "production", "cookie_secure": True, "allowed_origins": [ORIGIN]},
    ],
)
def test_unsafe_deployment_settings_rejected(overrides):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, database_url="postgresql+psycopg://u:p@localhost/db", **overrides)


def test_health_without_database_and_request_id(unit_client):
    response = unit_client.get("/healthz", headers={"X-Request-Id": "req_from_client"})
    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "request_id": "req_from_client",
        "data": {"status": "alive"},
        "error": None,
    }
    assert response.headers["x-request-id"] == "req_from_client"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_invalid_trace_id_is_replaced(unit_client):
    response = unit_client.get("/healthz", headers={"X-Request-Id": "x" * 129})
    assert response.json()["request_id"].startswith("req_")
    assert response.headers["x-request-id"] != "x" * 129


def test_database_unavailable_is_503_without_credentials(unit_client):
    response = unit_client.get("/readyz")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "UPSTREAM_UNAVAILABLE"
    assert "unused" not in response.text


@pytest.mark.parametrize(
    "method,path,status",
    [
        ("get", "/not-implemented", 404),
        ("delete", "/api/v1/session", 405),
        ("get", "/api/v1/inventory", 401),
        ("get", "/api/v1/updates", 401),
    ],
)
def test_framework_and_auth_failures_use_envelope(unit_client, method, path, status):
    response = getattr(unit_client, method)(path)
    assert response.status_code == status
    body = response.json()
    assert body["ok"] is False and body["data"] is None
    assert body["request_id"] == response.headers["x-request-id"]


def test_untrusted_host_rejected(unit_client):
    response = unit_client.get("/healthz", headers={"Host": "attacker.example"})
    assert response.status_code == 400
    assert response.json()["ok"] is False


def test_login_requires_exact_origin_before_database_access(unit_client):
    for origin in (None, "http://localhost:5173.attacker.test", "null"):
        headers = {"Origin": origin} if origin else {}
        response = unit_client.post(
            "/api/v1/session", headers=headers, json={"account": "alice", "password": "x"}
        )
        assert response.status_code == 403


def test_validation_does_not_echo_password_or_raw_input(unit_client):
    secret = "do-not-return-this-secret"
    response = unit_client.post(
        "/api/v1/session", headers={"Origin": ORIGIN}, json={"account": [], "password": secret}
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
    assert secret not in response.text and '"input"' not in response.text


def test_session_body_limit_with_and_without_content_length(unit_client):
    oversized = b"a" * 5000
    response = unit_client.post("/api/v1/session", content=oversized)
    assert response.status_code == 413
    response = unit_client.post(
        "/api/v1/session", content=iter([oversized]), headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 413


def test_credentialed_cors_is_explicit(unit_client):
    headers = {
        "Origin": ORIGIN,
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "x-csrf-token,idempotency-key",
    }
    response = unit_client.options("/api/v1/session/logout", headers=headers)
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == ORIGIN
    assert response.headers["access-control-allow-credentials"] == "true"
    headers["Origin"] = "https://attacker.test"
    response = unit_client.options("/api/v1/session/logout", headers=headers)
    assert "access-control-allow-origin" not in response.headers


def test_cursor_is_scoped_and_malformed_cursor_fails():
    cursor = encode_cursor("home_a", "lot_01")
    assert decode_cursor(cursor, "home_a") == "lot_01"
    from app.core.errors import AppError

    for raw in (cursor, "not!base64", "", "x" * 513):
        with pytest.raises(AppError):
            decode_cursor(raw, "home_b")


def test_decimal_null_and_aware_time_serialization():
    item = InventoryItem(
        lot_id="lot_1",
        name="未登记零食",
        category="snack",
        quantity=Decimal("12.5000"),
        unit="g",
        stored_at=datetime(2026, 10, 27, tzinfo=UTC),
        cooked_at=None,
        opened_at=None,
        version=0,
        information_gaps=["nutrition"],
        risk_state="unknown",
    )
    encoded = item.model_dump(mode="json")
    assert encoded["quantity"] == "12.5000" and encoded["cooked_at"] is None
    assert encoded["stored_at"].endswith("Z")
    assert item.model_copy(update={"quantity": None}).model_dump(mode="json")["quantity"] is None
    with pytest.raises(ValueError):
        UTCDateTime().process_bind_param(datetime(2026, 10, 27), None)


def test_structured_log_omits_sensitive_extras():
    record = logging.LogRecord("agentfridge", logging.INFO, "test", 1, "http_request", (), None)
    record.request_id = "req_test"
    record.status = 200
    record.password = "password-secret"
    record.cookie = "cookie-secret"
    record.query = "?apiKey=secret"
    record.exc_info = (RuntimeError, RuntimeError("exception-secret"), None)
    encoded = JsonFormatter().format(record)
    assert json.loads(encoded)["request_id"] == "req_test"
    assert "secret" not in encoded and "password" not in encoded and "cookie" not in encoded


def test_sse_diff_matches_frontend_event_schema():
    previous = {"inventory_version": 1, "profile_version": 0, "tasks": {}}
    current = {
        "inventory_version": 2,
        "profile_version": 0,
        "tasks": {"job_x": {"request_id": "req_job", "state": "succeeded", "updated_at": "now"}},
    }
    events = list(changed_events(previous, current))
    assert [event.event for event in events] == ["inventory.updated", "task.updated"]
    assert events[-1].data == {"task_id": "job_x", "request_id": "req_job", "state": "succeeded"}
    assert list(changed_events(current, current)) == []


def test_openapi_only_claims_implemented_routes(unit_client):
    schema = unit_client.get("/openapi.json").json()
    paths = schema["paths"]
    assert "/api/v1/session" in paths and "/api/v1/updates" in paths
    assert "/api/v1/food-events" not in paths and "/tools/proposals" not in paths
    quantity = schema["components"]["schemas"]["LotCorrection"]["properties"]["quantity"]
    assert {item["type"] for item in quantity["anyOf"]} == {"string", "null"}
