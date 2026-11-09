"""Real MCP SDK/ASGI transport; service/DB substitutes are explicitly local fixtures."""

import json
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from fridge_bridge.business import BUSINESS_INPUTS, prepare_tool_call
from fridge_bridge.contracts import BusinessResult, Renewal, ResultSubmission, digest

from relay_app import application
from relay_app.config import Settings
from relay_app.db import now
from relay_app.errors import RelayError
from relay_app.mcp_app import create_mcp_app
from relay_app.models import Grant, Result
from relay_app.service import RelayService

FIXTURES = (
    Path(__file__).resolve().parents[3] / "packages/bridge-contracts/fixtures/business_v0.2.json"
)
PACKETS = json.loads(FIXTURES.read_text(encoding="utf-8"))


def fixture_settings():
    return Settings(
        _env_file=None,
        env="test",
        database_url="postgresql+psycopg://unused:unused@127.0.0.1:1/contracts_relay_test",
        lease_keys={"local-1": "fixture-isolated-lease-key-2026-0001"},
        allowed_hosts=["testserver"],
        allowed_origins=["http://testserver"],
    )


def rpc(client, method, params=None, *, accept="application/json, text/event-stream"):
    response = client.post(
        "/mcp",
        headers={"Authorization": "Bearer fixture", "Accept": accept},
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
    )
    assert response.status_code == 200, response.text
    if "text/event-stream" in response.headers["content-type"]:
        return json.loads(
            next(line[6:] for line in response.text.splitlines() if line.startswith("data: "))
        )
    return response.json()


@pytest.mark.parametrize("json_response", [True, False])
def test_sdk_auth_discovery_invocation_and_error_envelopes(monkeypatch, json_response):
    monkeypatch.setattr(
        application,
        "create_mcp_app",
        lambda s, c: create_mcp_app(s, c, json_response=json_response),
    )
    app = application.create_app(fixture_settings())
    service = app.state.service

    def authenticate(bearer, kind):
        if bearer != "Bearer fixture":
            raise RelayError(401, "UNAUTHENTICATED", "Fixture credential required")
        return "grant_1"

    monkeypatch.setattr(service, "authenticate", authenticate)
    monkeypatch.setattr(service, "tools", lambda grant: list(BUSINESS_INPUTS))
    monkeypatch.setattr(service, "request_id", lambda grant: "request_1")
    enqueue, finish = MagicMock(), MagicMock()
    monkeypatch.setattr(service, "enqueue", enqueue)
    monkeypatch.setattr(service, "finish_wait", finish)
    envelope = {
        "ok": True,
        "request_id": "request_1",
        "error": None,
        "data": deepcopy(PACKETS["tool_outputs"]["fridge_context"]),
    }
    state = {"business_result": envelope, "mode": "active"}
    monkeypatch.setattr(service, "grant_status", lambda *args: state)
    with TestClient(app) as client:
        assert client.post("/mcp", json={}).status_code == 401
        initialized = rpc(
            client,
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "contract-test", "version": "1"},
            },
        )
        assert "protocolVersion" in initialized["result"]
        tools = rpc(client, "tools/list")["result"]["tools"]
        assert len(tools) == 7
        schemas = {tool["name"]: tool["inputSchema"] for tool in tools}
        assert schemas["fridge_context"] != schemas["fridge_proposal_create"]
        assert all("outputSchema" in tool for tool in tools)
        arguments = {"execution_id": "exec_1", "business": {}}
        success = rpc(client, "tools/call", {"name": "fridge_context", "arguments": arguments})
        result = success["result"]
        assert result["isError"] is False and result["structuredContent"]["ok"] is True
        assert json.loads(result["content"][0]["text"]) == result["structuredContent"]
        assert enqueue.call_count == 1 and finish.call_args.args[-1] is True
        invalid = rpc(
            client, "tools/call", {"name": "fridge_proposal_create", "arguments": arguments}
        )
        assert invalid.get("error") or invalid["result"]["isError"]
        assert enqueue.call_count == 1
        state["business_result"]["data"] = {}
        bad_output = rpc(client, "tools/call", {"name": "fridge_context", "arguments": arguments})
        assert bad_output["result"]["structuredContent"]["error"]["code"] == "TOOL_RESULT_INVALID"
        state.update(
            business_result=None, reply_deadline_at="2000-01-01T00:00:00+00:00", delivery_attempt=1
        )
        timed_out = rpc(client, "tools/call", {"name": "fridge_context", "arguments": arguments})
        assert timed_out["result"]["structuredContent"]["error"]["code"] == "OUTCOME_UNKNOWN"


def test_result_ref_scope_and_night_batch_are_both_checked():
    grant = SimpleNamespace(allowed_kinds=["meal"], result_refs=["p_1"], batch_id="b_1")
    RelayService._scope(grant, "fridge_proposal_get", {"result_ref": "p_1"})
    for tool, args in [
        ("fridge_proposal_get", {"proposal_ref": "p_1"}),
        ("fridge_proposal_get", {"result_ref": "p_other"}),
        ("fridge_profile_commit", {"batch_id": "b_1", "result_ref": "p_other"}),
        ("fridge_profile_commit", {"batch_id": "b_other", "result_ref": "p_1"}),
    ]:
        with pytest.raises(RelayError) as exc:
            RelayService._scope(grant, tool, args)
        assert exc.value.status == 403


def submission_fixture(monkeypatch):
    stamp = now()
    sessions = MagicMock()
    db = sessions.begin.return_value.__enter__.return_value
    service = RelayService(sessions, fixture_settings())
    call = prepare_tool_call("fridge_context", {}, execution_id="exec_1")
    command = SimpleNamespace(
        id="cmd_1",
        tool="fridge_context",
        call=call.model_dump(mode="json"),
        grant_id="grant_1",
        payload_hash="0" * 64,
        attempt=1,
        accepted_at=stamp - timedelta(seconds=1),
        execution_not_after=stamp + timedelta(seconds=10),
        reply_deadline_at=stamp + timedelta(seconds=15),
        reconcile_until=stamp + timedelta(days=1),
        waiter_state="waiting",
        delivery_state="leased",
    )
    delivery = SimpleNamespace(attempt=1, lease_until=stamp + timedelta(seconds=5))
    grant = SimpleNamespace(
        registration={"request_id": "request_1", "context_id": "context_1"},
        revoked_at=None,
        expires_at=stamp + timedelta(seconds=30),
    )
    stored = {}

    def add(row):
        if isinstance(row, Result):
            stored["result"] = row

    db.add.side_effect = add
    db.get.side_effect = lambda model, key: grant if model is Grant else stored.get("result")
    monkeypatch.setattr(service, "_owned", lambda *args: (command, delivery))
    result = BusinessResult(
        ok=True, request_id="request_1", error=None, data=PACKETS["tool_outputs"]["fridge_context"]
    )
    request = ResultSubmission(
        execution_id="exec_1",
        delivery_attempt=1,
        lease_token="t" * 32,
        payload_hash=command.payload_hash,
        receipt_id="receipt_1",
        completed_at=stamp,
        business_result=result,
        result_hash=digest(result.model_dump(mode="json")),
    )
    return service, command, delivery, grant, request, stored


def test_lost_receipt_ack_is_idempotent_and_conflicting_result_rejected(monkeypatch):
    service, command, _, _, request, stored = submission_fixture(monkeypatch)
    first = service.submit("install_1", command.id, request)
    assert first["mode"] == "active" and stored["result"].receipt_id == "receipt_1"
    assert service.submit("install_1", command.id, request) == first
    request.receipt_id = "different_receipt"
    with pytest.raises(RelayError) as exc:
        service.submit("install_1", command.id, request)
    assert exc.value.code == "RESULT_CONFLICT"


@pytest.mark.parametrize("case", ["generation", "lease_expired", "revoked", "disconnected", "late"])
def test_late_results_are_reconciliation_only(monkeypatch, case):
    service, command, delivery, grant, request, _ = submission_fixture(monkeypatch)
    if case == "generation":
        command.attempt = 2
    elif case == "lease_expired":
        delivery.lease_until = now() - timedelta(seconds=1)
    elif case == "revoked":
        grant.revoked_at = now()
    elif case == "disconnected":
        command.waiter_state = "abandoned"
    else:
        command.reply_deadline_at = now() - timedelta(seconds=1)
    assert service.submit("install_1", command.id, request)["mode"] == "reconciliation_only"


def test_old_lease_generation_cannot_renew(monkeypatch):
    service, command, _, _, _, _ = submission_fixture(monkeypatch)
    monkeypatch.setattr(service, "_active", lambda *args: None)
    command.attempt = 2
    with pytest.raises(RelayError) as exc:
        service.renew(
            "install_1",
            command.id,
            Renewal(execution_id="exec_1", delivery_attempt=1, lease_token="t" * 32),
        )
    assert exc.value.code == "LEASE_EXPIRED"
