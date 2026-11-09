"""Prototype boundary checks; no relay DB, connector or cloud deployment is simulated."""

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from fridge_bridge.contracts import Renewal, ToolInput
from pydantic import ValidationError

from relay_app.application import BoundaryMiddleware, create_app
from relay_app.config import Settings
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
