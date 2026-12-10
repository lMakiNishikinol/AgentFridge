"""测试夹具：用 httpx.MockTransport 模拟 relay 与本地业务，不打真实网络。"""

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fridge_bridge.contracts import digest

from connector_app.app import Connector
from connector_app.business import BusinessClient
from connector_app.config import Settings
from connector_app.journal import Journal
from connector_app.relay import RelayClient

NOW = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)

# T01 的最小合法 ContextResult
CONTEXT_DATA = {
    "context_id": "ctx_1",
    "versions": {},
    "inventory": [],
    "profile": {"explicit": None, "inferred": []},
    "candidates": [],
    "evidence": [],
    "missing_fields": [],
}

# T05 的业务输入与成功结果，二者按契约互相绑定
REVIEW_ARGS = {
    "result_ref": "proposal_1",
    "expected_proposal_version": 1,
    "payload_hash": "c" * 64,
    "semantic_ok": True,
    "issues": [],
}
REVIEW_RESULT = {
    "result_ref": "proposal_1",
    "proposal_version": 1,
    "payload_hash": "c" * 64,
    "review_status": "passed",
    "issues": [],
}


def relay_ok(data):
    """relay 的成功包络（data 为工具结果或投递）。"""
    return {"ok": True, "request_id": "relay_req", "data": data, "error": None}


def relay_error(status, code):
    return httpx.Response(
        status,
        json={
            "ok": False,
            "request_id": "relay_req",
            "data": None,
            "error": {"code": code, "message": code},
        },
    )


def biz_ok(data):
    """本地业务成功包络：request_id 由 connector 注入，本地不返回。"""
    return {"ok": True, "data": data, "error": None}


class Clock:
    def __init__(self, start=NOW):
        self.at = start

    def __call__(self):
        return self.at

    def advance(self, seconds):
        self.at += timedelta(seconds=seconds)


def make_delivery(**overrides):
    delivery = {
        "command_id": "cmd_1",
        "execution_id": "exec_1",
        "grant_id": "grant_1",
        "request_id": "req_1",
        "task_id": "task_1",
        "invocation_id": "inv_1",
        "context_id": "ctx_1",
        "tool": "fridge_context",
        "operation_id": None,
        "arguments": {},
        "payload_hash": "a" * 64,
        "delivery_attempt": 1,
        "lease_token": "t" * 40,
        "accepted_at": NOW.isoformat(),
        "lease_until": (NOW + timedelta(seconds=10)).isoformat(),
        "execution_not_after": (NOW + timedelta(seconds=20)).isoformat(),
        "reply_deadline_at": (NOW + timedelta(seconds=25)).isoformat(),
    }
    delivery.update(overrides)
    return delivery


def write_delivery(**overrides):
    """T05 写工具投递：带 operation_id 与绑定的业务参数。"""
    values = {
        "tool": "fridge_review_record",
        "operation_id": "op_1",
        "arguments": dict(REVIEW_ARGS),
        "payload_hash": "b" * 64,
    }
    values.update(overrides)
    return make_delivery(**values)


def make_settings(tmp_path, **overrides):
    values = {
        "relay_url": "http://127.0.0.1:8010",
        "relay_token": "r" * 32,
        "business_url": "http://127.0.0.1:8000",
        "business_token": "b" * 32,
        "consumer_id": "connector_1",
        "journal_path": tmp_path / "connector.sqlite3",
        "poll_wait_seconds": 5,
        "renew_seconds": 3,
        "heartbeat_seconds": 10,
        "retry_base_seconds": 0.5,
        "retry_max_seconds": 30,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


class RelayStub:
    """按 relay 的 B01／续租／B06／心跳路由应答并记录请求。"""

    def __init__(self, deliveries=()):
        self.deliveries = [dict(item) for item in deliveries]
        self.claim_calls = []
        self.renew_calls = []
        self.result_calls = []
        self.heartbeats = []
        self.claim_failures = 0
        self.renew_refused = False
        self.result_failures = 0
        self.result_refusals = []
        self.stored = {}
        self.on_result = None

    def transport(self):
        return httpx.MockTransport(self._handle)

    def _handle(self, request):
        path = request.url.path
        body = json.loads(request.content) if request.content else None
        if path == "/bridge/v1/commands/claim":
            self.claim_calls.append(body)
            if self.claim_failures:
                self.claim_failures -= 1
                raise httpx.ConnectError("relay 不可达", request=request)
            if not self.deliveries:
                return httpx.Response(204)
            return httpx.Response(200, json=relay_ok(self.deliveries.pop(0)))
        if path.endswith("/renew"):
            self.renew_calls.append(body)
            if self.renew_refused:
                return relay_error(409, "LEASE_EXPIRED")
            return httpx.Response(
                200,
                json=relay_ok({"lease_until": NOW.isoformat(), "stop_requested": False}),
            )
        if path.endswith("/result"):
            self.result_calls.append(body)
            if self.result_failures:
                self.result_failures -= 1
                raise httpx.ConnectError("回执未送达", request=request)
            if self.result_refusals:
                status, code = self.result_refusals.pop(0)
                return relay_error(status, code)
            command_id = path.split("/")[-2]
            self.stored[command_id] = body
            if self.on_result is not None:
                self.on_result()
            return httpx.Response(
                200,
                json=relay_ok(
                    {
                        "stored": True,
                        "command_id": command_id,
                        "result_hash": body["result_hash"],
                        "mode": "active",
                    }
                ),
            )
        if path == "/bridge/v1/heartbeats":
            self.heartbeats.append(body)
            return httpx.Response(200, json=relay_ok({"accepted": True, "bridge_protocol": "0.1"}))
        raise AssertionError(f"未预期的 relay 路径：{path}")


class BusinessStub:
    """按固定分派表路径应答本地 T 服务并记录请求。"""

    def __init__(self):
        self.executions = []
        self.lookups = []
        self.health_calls = 0
        self.fail_execute = None
        self.lookup_state = "not_started"
        self.committed = {}
        self.healthy = True
        self.override = None
        self.data = {"fridge_context": CONTEXT_DATA, "fridge_review_record": REVIEW_RESULT}

    def transport(self):
        return httpx.MockTransport(self._handle)

    def _handle(self, request):
        path = request.url.path
        if path == "/healthz":
            self.health_calls += 1
            return httpx.Response(200 if self.healthy else 500, json={"ok": True})
        if path.startswith("/v1/operations/"):
            operation_id = path.rsplit("/", 1)[-1]
            self.lookups.append({"operation_id": operation_id, "params": dict(request.url.params)})
            if self.lookup_state == "committed":
                return httpx.Response(
                    200,
                    json={
                        "state": "committed",
                        "result": biz_ok(self.committed.get(operation_id, {})),
                    },
                )
            return httpx.Response(200, json={"state": self.lookup_state})
        if path.startswith("/v1/tools/"):
            tool = path.rsplit("/", 1)[-1]
            payload = json.loads(request.content)
            self.executions.append({"path": path, "tool": tool, "json": payload})
            if self.fail_execute == "network":
                raise httpx.ConnectError("本地业务不可达", request=request)
            if self.fail_execute == "http":
                return httpx.Response(503, json={"ok": False, "data": None})
            data = self.override if self.override is not None else self.data[tool]
            return httpx.Response(200, json=biz_ok(data))
        raise AssertionError(f"未预期的本地业务路径：{path}")


class Harness:
    def __init__(self, tmp_path, deliveries=(), settings=None, sleep=None):
        self.settings = settings or make_settings(tmp_path)
        self.clock = Clock()
        self.slept = []
        self.sleep = sleep or self.slept.append
        self.relay = RelayStub(deliveries)
        self.business = BusinessStub()
        self.journal = Journal(self.settings.journal_path)
        self._clients = []
        self.connector = self._build()

    def _build(self):
        relay_client = RelayClient(
            self._client(self.settings.relay_url, self.relay.transport()), self.settings.relay_token
        )
        business_client = BusinessClient(
            self._client(self.settings.business_url, self.business.transport()),
            self.settings.business_token,
        )
        return Connector(
            self.settings,
            relay_client,
            business_client,
            self.journal,
            now=self.clock,
            sleep=self.sleep,
        )

    def _client(self, base_url, transport):
        client = httpx.Client(base_url=base_url, transport=transport)
        self._clients.append(client)
        return client

    def restart(self):
        """模拟进程重启：关闭旧日志连接，用同一 SQLite 文件重新装配。"""
        self.connector.close()
        self.journal = Journal(self.settings.journal_path)
        self.connector = self._build()
        return self.connector

    def close(self):
        for client in self._clients:
            client.close()
        self.journal.close()


@pytest.fixture
def harness(tmp_path):
    created = []

    def build(deliveries=(), sleep=None, **settings):
        item = Harness(
            tmp_path,
            deliveries,
            make_settings(tmp_path, **settings) if settings else None,
            sleep=sleep,
        )
        created.append(item)
        return item

    yield build
    for item in created:
        item.close()


def result_hash(body):
    return digest(body)
