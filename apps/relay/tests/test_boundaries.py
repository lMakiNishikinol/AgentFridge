"""Prototype boundary checks; no relay DB, connector or cloud deployment is simulated."""

import asyncio
from contextlib import nullcontext
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from fridge_bridge.contracts import GrantRegistration, Renewal, ToolInput
from pydantic import ValidationError

from relay_app.application import BoundaryMiddleware, create_app
from relay_app.config import Settings
from relay_app.db import now
from relay_app.errors import RelayError
from relay_app.service import RelayService


@pytest.fixture
def settings():
    return Settings(
        _env_file=None,
        env="test",
        database_url="postgresql+psycopg://unused:unused@127.0.0.1:1/boundary_relay_test",
        lease_keys={"local-1": "isolated-boundary-test-key-value-2026"},
        allowed_hosts=["testserver"],
        allowed_origins=["http://testserver"],
    )


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings), raise_server_exceptions=False) as client:
        yield client


def test_http_header_bytes_are_decoded_without_utf8_assumptions(settings):
    packets = []

    async def endpoint(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(packet):
        packets.append(packet)

    scope = {
        "type": "http",
        "path": "/health",
        "headers": [(b"host", b"testserver"), (b"x-unused", b"\xff")],
        "state": {},
    }
    asyncio.run(BoundaryMiddleware(endpoint, None, settings)(scope, receive, send))
    assert packets[0]["status"] == 200


def test_malformed_host_is_a_client_error(client):
    response = client.get("/health", headers={"Host": "["})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "HOST_REJECTED"


def test_non_ascii_lease_is_rejected_without_a_server_error(settings, monkeypatch):
    service = RelayService(None, settings)
    db = MagicMock()
    db.scalar.side_effect = [SimpleNamespace(enabled=True), SimpleNamespace()]
    db.get.return_value = SimpleNamespace(installation_id="install_1", execution_id="exec_1")
    monkeypatch.setattr(service, "_token", lambda delivery: "valid-ascii-lease-token")
    request = Renewal(execution_id="exec_1", delivery_attempt=1, lease_token="é" * 24)
    with pytest.raises(RelayError) as error:
        service._owned(db, "install_1", "command_1", request)
    assert error.value.status == 403


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_nonfinite_business_values_are_rejected_before_hashing(value):
    with pytest.raises(ValidationError):
        ToolInput(execution_id="exec_1", business={"nested": [{"value": value}]})


def _grant(seconds):
    return GrantRegistration(
        grant_id="grant_ttl",
        request_id="request_1",
        task_id="task_1",
        invocation_id="invoke_1",
        context_id="context_1",
        role="planner",
        allowed_tools=["fridge_context"],
        token_sha256="0" * 64,
        expires_at=now() + timedelta(seconds=seconds),
    )


def _sessions():
    """只满足 register 用到的两次查询：安装行存在、同 ID 与同令牌尚未占用。"""
    db = MagicMock()
    db.scalar.side_effect = [SimpleNamespace(enabled=True), None]
    db.get.return_value = None
    sessions = MagicMock()
    sessions.begin.return_value = nullcontext(db)
    return sessions


def test_grant_ttl_upper_bound_comes_from_settings(settings):
    """grant 有效期上限可配置：默认 300 秒，放宽后接受更长 TTL。"""
    with pytest.raises(RelayError) as error:
        RelayService(_sessions(), settings).register("install_1", _grant(600))
    assert error.value.status == 422 and error.value.code == "GRANT_TTL_INVALID"
    relaxed = settings.model_copy(update={"grant_ttl_max_seconds": 600})
    assert RelayService(_sessions(), relaxed).register("install_1", _grant(600)) == {
        "grant_id": "grant_ttl",
        "registered": True,
        "revoked": False,
    }

