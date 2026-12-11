import json
import logging
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import patch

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


def test_ready_probe_reports_unmigrated_database_as_unavailable(unit_client):
    """An empty alembic_version is a not-ready state, not an unexpected 500."""

    class Result:
        def scalar_one_or_none(self):
            return None

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, *args, **kwargs):
            return Result()

    class Engine:
        def connect(self):
            return Connection()

    with patch.object(unit_client.app.state, "engine", Engine()):
        response = unit_client.get("/readyz")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "UPSTREAM_UNAVAILABLE"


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


def test_every_registered_user_route_rejects_anonymous_access_with_envelope(unit_client):
    """A new route must not become a public JSON endpoint or skip the envelope."""
    schema = unit_client.get("/openapi.json").json()
    # Probes are public; logout is idempotent and succeeds without a session.
    public = {"/healthz", "/readyz", "/api/v1/session/logout"}
    checked = 0
    for path, operations in schema["paths"].items():
        if path in public:
            continue
        for method in operations:
            if method not in {"get", "post"}:
                continue
            url = path.replace("{lot_id}", "lot_x").replace("{recipe_id}", "rec_x")
            url = url.replace("{event_id}", "edge_x").replace("{intake_id}", "intake_x")
            url = url.replace("{task_id}", "task_x").replace("{photo_id}", "photo_x")
            url = url.replace("{agent}", "main").replace("{route_id}", "1234abcd")
            url = url.replace("{experiment_ref}", "experiment_x")
            response = unit_client.request(
                method.upper(), url, headers={"Origin": ORIGIN, "Content-Type": "application/json"}
            )
            body = response.json()
            assert response.status_code >= 400, (method, path, response.status_code)
            assert body["ok"] is False and body["data"] is None and body["error"], (method, path)
            checked += 1
    assert checked == 62, f"expected 62 guarded operations of 65, checked {checked}"


def test_success_responses_keep_the_json_envelope(unit_client):
    """Only media bytes, SSE and the connector channel may skip the Web Envelope."""
    schema = unit_client.get("/openapi.json").json()
    raw_success = {"/api/v1/media/{photo_id}", "/api/v1/updates"}
    # 下行通道与运行时回传按 connector 契约回 {ok, data, error}，没有 request_id；
    # 服务通道的媒体授权按 media_ref 回裸 JSON，由服务令牌鉴权、不属于 Web 会话。
    bridge_success = {
        "/v1/tools/{tool}",
        "/v1/operations/{operation_id}",
        "/v1/runtime/results",
        "/v1/runtime/invocations/{invocation_id}",
        "/api/v1/service/media/{media_ref}",
        "/api/v1/service/media/{media_ref}/bytes",
    }
    checked = 0
    for path, operations in schema["paths"].items():
        for method, operation in operations.items():
            if method not in {"get", "post"}:
                continue
            for code, response in operation["responses"].items():
                if not code.startswith("2"):
                    continue
                if path in bridge_success:
                    continue
                content = response.get("content", {})
                json_schema = content.get("application/json", {}).get("schema", {})
                if path in raw_success:
                    assert not json_schema, (path, method, code)
                    continue
                reference = json_schema.get("$ref", "")
                assert reference.startswith("#/components/schemas/Envelope"), (
                    path,
                    method,
                    code,
                    reference,
                    sorted(content),
                )
                checked += 1
    assert checked == 57, f"expected 57 enveloped 2xx responses, checked {checked}"


def test_security_headers_cover_success_and_error_envelopes(unit_client):
    """Trace id, nosniff, no-referrer and no-store stay on both response paths."""
    success = unit_client.get("/healthz")
    assert success.headers["referrer-policy"] == "no-referrer"
    assert success.headers["x-content-type-options"] == "nosniff"
    assert success.headers["x-request-id"] == success.json()["request_id"]
    failure = unit_client.get("/api/v1/inventory")
    assert failure.status_code == 401
    assert failure.headers["cache-control"] == "no-store"
    assert failure.headers["referrer-policy"] == "no-referrer"
    assert failure.headers["x-request-id"] == failure.json()["request_id"]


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
    assert "/api/v1/food-events" in paths and "/tools/proposals" not in paths
    quantity = schema["components"]["schemas"]["LotCorrection"]["properties"]["quantity"]
    assert {item["type"] for item in quantity["anyOf"]} == {"string", "null"}


def test_success_status_codes_match_the_specification(unit_client):
    """规范只给 POST /session 201、POST /food-events 与 W08 发送 202，其余 2xx 一律 200。"""
    schema = unit_client.get("/openapi.json").json()
    codes = {
        (method.upper(), path): sorted(code for code in operation["responses"] if code[0] == "2")
        for path, operations in schema["paths"].items()
        for method, operation in operations.items()
        if method in {"get", "post"}
    }
    assert codes[("POST", "/api/v1/session")] == ["201"]
    assert codes[("POST", "/api/v1/food-events")] == ["202"]
    # W08 异步受理：发送端点立即回 202 + task_id，真实阶段由任务读取端点给出。
    assert codes[("POST", "/api/v1/chat/conversations/{agent}/{route_id}/messages")] == ["202"]
    exceptions = {key for key, value in codes.items() if key[0] == "POST" and value != ["200"]}
    assert exceptions == {
        ("POST", "/api/v1/session"),
        ("POST", "/api/v1/food-events"),
        ("POST", "/api/v1/chat/conversations/{agent}/{route_id}/messages"),
    }, exceptions
    assert {code for value in codes.values() for code in value} == {"200", "201", "202"}


def test_unmatched_paths_and_methods_still_return_the_envelope(unit_client):
    """未注册路径、不支持的方法、错误 Content-Type 都不能退化成 FastAPI 默认 `detail`。"""
    cases = [
        ("get", "/api/v1/does-not-exist", {"Origin": ORIGIN}),
        ("delete", "/api/v1/inventory", {"Origin": ORIGIN}),
        ("get", "/api/v1/inventory", {"Origin": ORIGIN}),
        ("post", "/api/v1/session", {"Origin": ORIGIN, "Content-Type": "text/plain"}),
    ]
    for method, url, request_headers in cases:
        response = unit_client.request(method.upper(), url, headers=request_headers, content=b"x")
        body = response.json()
        assert response.status_code >= 400, (method, url, response.status_code)
        assert set(body) == {"ok", "request_id", "data", "error"}, (method, url, body)
        assert body["ok"] is False and body["data"] is None and body["error"]["code"]
        assert response.headers["x-request-id"] == body["request_id"]
        assert response.headers["content-type"].startswith("application/json")

