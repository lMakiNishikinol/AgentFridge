"""AgentArts 适配器单测：全部走 httpx.MockTransport 替身，不触网、不调用真实模型。"""

import asyncio
import json
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fridge_bridge.runtime import NightRequest, PlannerRequest, ReviewerRequest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.errors import AppError
from app.integration.agentarts_runtime import (
    GATEWAY_USER_HEADER,
    GATEWAY_USER_ID,
    SESSION_HEADER,
    AgentArtsCloudRuntime,
    build_cloud_runtime,
    v11_signed_headers,
)
from app.integration.ports import DisabledCloudRuntime

NOW = datetime(2026, 11, 22, 10, 0, tzinfo=UTC)
REGION = "cn-north-4"
ENDPOINT = "https://agentarts.example.test"
INVOCATION_PATH = "/runtimes/agentfridge/invocations"
HOUSEHOLD_ID = "hh_1"


def _settings(**overrides) -> Settings:
    values = {
        "_env_file": None,
        "env": "test",
        "database_url": "postgresql+psycopg://unused:unused@127.0.0.1:1/unused",
        "allowed_hosts": ["testserver"],
        "allowed_origins": ["http://localhost:5173"],
        "agentarts_enabled": True,
        "agentarts_endpoint": ENDPOINT,
        "agentarts_region": REGION,
        "agentarts_timeout": 2,
    }
    values.update(overrides)
    return Settings(**values)


@pytest.fixture(autouse=True)
def cloud_credentials(monkeypatch):
    # 只注入假的 AK/SK；真实凭据不得进入仓库或测试。
    monkeypatch.setenv("HUAWEICLOUD_SDK_AK", "test-ak")
    monkeypatch.setenv("HUAWEICLOUD_SDK_SK", "test-sk")


def planner_request() -> PlannerRequest:
    return PlannerRequest(
        request_id="req_1",
        task_id="task_1",
        invocation_id="inv_1",
        context_id="ctx_1",
        execution_not_after=NOW,
        reply_deadline_at=NOW + timedelta(minutes=5),
        agent="main",
        route_id="0a1b2c3d",
        thread_id="thread_1",
        checkpoint_id="cp_1",
        query="今晚吃什么",
    )


def reviewer_request() -> ReviewerRequest:
    return ReviewerRequest(
        request_id="req_2",
        task_id="task_1",
        invocation_id="inv_2",
        context_id="ctx_1",
        execution_not_after=NOW,
        reply_deadline_at=NOW + timedelta(minutes=5),
        planner_invocation_id="inv_1",
        checkpoint_id="cp_1",
        result_ref="result_1",
        expected_proposal_version=1,
        payload_hash="a" * 64,
    )


def night_request() -> NightRequest:
    return NightRequest(
        request_id="req_3",
        task_id="task_1",
        invocation_id="inv_3",
        context_id="ctx_1",
        execution_not_after=NOW,
        reply_deadline_at=NOW + timedelta(minutes=5),
        batch_id="batch_1",
        expected_profile_version=0,
        evidence_refs=["ev_1"],
        checkpoint_id="cp_1",
    )


def entry_payload() -> dict:
    return {
        "request_id": "req_1",
        "task_id": "task_1",
        "invocation_id": "inv_1",
        "state": "succeeded",
        "reply": "今晚建议番茄鸡蛋面",
        "result_ref": "result_1",
        "review_status": "passed",
        "missing_fields": [],
        "error": None,
        "domain": "meal",
        "stage": "proposal",
    }


def runtime_payload(request: httpx.Request) -> dict:
    """按请求体回绑同一组标识，供 review/night 的 correlate_runtime 校验。"""
    inner = json.loads(request.content)["input"]["request"]
    return {
        "request_id": inner["request_id"],
        "task_id": inner["task_id"],
        "invocation_id": inner["invocation_id"],
        "state": "succeeded",
        "reply": "已处理",
        "result_ref": "result_1",
        "review_status": "passed",
        "missing_fields": [],
        "error": None,
    }


@asynccontextmanager
async def _runtime(handler, *, settings=None):
    """注入替身客户端并记录每一次上游请求，断言只针对这些请求。"""
    calls: list[httpx.Request] = []

    def dispatch(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return handler(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(dispatch)) as client:
        yield AgentArtsCloudRuntime(settings or _settings(), client=client), calls


def test_plan_signs_with_v11_and_wraps_scope_payload():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=entry_payload())

    request = planner_request()

    async def scenario():
        async with _runtime(handler) as (runtime, calls):
            response = await runtime.plan(request, household_id=HOUSEHOLD_ID, input_version=7)
        return response, calls

    response, calls = asyncio.run(scenario())
    assert (response.state, response.domain, response.stage) == ("succeeded", "meal", "proposal")
    # 只发一次数据面调用：不再有任何 IAM 取 token 的往返。
    assert len(calls) == 1
    invocation = calls[0]
    assert invocation.url.path == INVOCATION_PATH
    assert invocation.url.host == "agentarts.example.test"
    # ② canonical query 必须为空：实际请求 URL 一个 query 都不能带。
    assert invocation.url.query == b""

    authorization = invocation.headers["Authorization"]
    assert authorization.startswith("V11-HMAC-SHA256 Credential=test-ak/")
    assert f"/{REGION}/apic, SignedHeaders=" in authorization
    assert "Signature=" in authorization
    # 参与签名的头固定这 7 个（字典序小写）；少一个或多一个都要同步规范头，否则网关重算即 401。
    assert authorization.split("SignedHeaders=")[1].split(",")[0] == (
        "accept;content-type;host;x-hw-agentarts-session-id;"
        "x-hw-agentgateway-user-id;x-sdk-content-sha256;x-sdk-date"
    )
    # 参与签名的 host 必须与真正发出的 Host 一致。
    assert invocation.headers["host"] == "agentarts.example.test"

    # ③ 三个业务/网关头都在。
    assert invocation.headers[GATEWAY_USER_HEADER] == GATEWAY_USER_ID
    session_id = invocation.headers[SESSION_HEADER]
    assert uuid.UUID(session_id).version == 4
    assert invocation.headers["content-type"] == "application/json"
    assert invocation.headers["accept"].startswith("application/json")

    # ④ 云端要求的包装形状：input.scope + input.request + entry。
    assert json.loads(invocation.content) == {
        "input": {
            "scope": {"household_id": HOUSEHOLD_ID, "task_id": "task_1", "input_version": 7},
            "request": request.model_dump(mode="json"),
        },
        "entry": "R02",
    }
    # 请求体里不得把 PlannerRequest 直接当 input 发出去。
    assert "request_id" not in json.loads(invocation.content)["input"]


def test_review_and_night_send_entry_and_scope():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=runtime_payload(request))

    async def scenario():
        async with _runtime(handler) as (runtime, calls):
            reviewed = await runtime.review(reviewer_request(), household_id=HOUSEHOLD_ID)
            nightly = await runtime.night(night_request(), household_id=HOUSEHOLD_ID)
        return reviewed, nightly, calls

    reviewed, nightly, calls = asyncio.run(scenario())
    assert (reviewed.state, nightly.state) == ("succeeded", "succeeded")
    review_body, night_body = (json.loads(request.content) for request in calls)
    assert review_body["entry"] == "review"
    assert review_body["input"]["scope"] == {"household_id": HOUSEHOLD_ID, "task_id": "task_1"}
    assert review_body["input"]["request"]["planner_invocation_id"] == "inv_1"
    assert night_body["entry"] == "night"
    assert night_body["input"]["scope"] == {"household_id": HOUSEHOLD_ID, "task_id": "task_1"}
    assert night_body["input"]["request"]["batch_id"] == "batch_1"


def test_scope_falls_back_to_configured_single_household():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=entry_payload())

    async def scenario():
        async with _runtime(handler, settings=_settings(connector_household_id="hh_cfg")) as (
            runtime,
            calls,
        ):
            await runtime.plan(planner_request())
        return calls

    calls = asyncio.run(scenario())
    body = json.loads(calls[0].content)
    assert body["input"]["scope"] == {"household_id": "hh_cfg", "task_id": "task_1"}


def test_missing_household_id_is_rejected_without_request():
    async def scenario():
        async with _runtime(lambda request: httpx.Response(200, json=entry_payload())) as (
            runtime,
            calls,
        ):
            with pytest.raises(AppError) as error:
                await runtime.plan(planner_request())
        return error.value, calls

    error, calls = asyncio.run(scenario())
    # 不许用占位家庭兜底：明确 422，且一个请求都不发。
    assert (error.status, error.code) == (422, "VALIDATION_ERROR")
    assert error.details == {"entry": "R02"}
    assert calls == []


def test_missing_credentials_returns_503(monkeypatch):
    monkeypatch.delenv("HUAWEICLOUD_SDK_AK", raising=False)
    monkeypatch.delenv("HUAWEICLOUD_SDK_SK", raising=False)

    async def scenario():
        async with _runtime(lambda request: httpx.Response(200, json=entry_payload())) as (
            runtime,
            calls,
        ):
            with pytest.raises(AppError) as error:
                await runtime.plan(planner_request(), household_id=HOUSEHOLD_ID)
        return error.value, calls

    error, calls = asyncio.run(scenario())
    assert (error.status, error.code) == (503, "UPSTREAM_CREDENTIALS_MISSING")
    assert calls == []


def test_session_id_is_new_for_each_business_call():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=entry_payload())

    async def scenario():
        async with _runtime(handler) as (runtime, calls):
            await runtime.plan(planner_request(), household_id=HOUSEHOLD_ID)
            await runtime.plan(planner_request(), household_id=HOUSEHOLD_ID)
        return [request.headers[SESSION_HEADER] for request in calls]

    session_ids = asyncio.run(scenario())
    assert len(set(session_ids)) == 2
    assert all(uuid.UUID(value).version == 4 for value in session_ids)


def test_sse_invocation_reads_final_json():
    stream = (
        ": keep-alive\n\n"
        'event: message\ndata: {"stage":"planning"}\n\n'
        f"event: message\ndata: {json.dumps(entry_payload(), ensure_ascii=False)}\n\n"
        "data: [DONE]\n\n"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=stream)

    async def scenario():
        async with _runtime(handler) as (runtime, calls):
            response = await runtime.plan(planner_request(), household_id=HOUSEHOLD_ID)
        return response, calls

    response, calls = asyncio.run(scenario())
    assert response.reply == "今晚建议番茄鸡蛋面"
    assert calls[-1].headers["Accept"] == "application/json, text/event-stream"


def test_unauthorized_invocation_maps_to_upstream_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"message": "Authentication failed!"})

    async def scenario():
        async with _runtime(handler) as (runtime, _):
            with pytest.raises(AppError) as error:
                await runtime.plan(planner_request(), household_id=HOUSEHOLD_ID)
        return error.value

    error = asyncio.run(scenario())
    assert (error.status, error.code) == (503, "UPSTREAM_UNAUTHORIZED")
    assert error.details == {"upstream_status": 401, "entry": "R02"}


@pytest.mark.parametrize(
    ("status", "code", "retry_after"),
    [(403, "UPSTREAM_FORBIDDEN", None), (429, "UPSTREAM_RATE_LIMITED", "7")],
)
def test_forbidden_and_rate_limit_map_to_distinct_codes(status, code, retry_after):
    def handler(request: httpx.Request) -> httpx.Response:
        headers = {"Retry-After": retry_after} if retry_after else {}
        return httpx.Response(status, headers=headers, json={})

    async def scenario():
        async with _runtime(handler) as (runtime, _):
            with pytest.raises(AppError) as error:
                await runtime.plan(planner_request(), household_id=HOUSEHOLD_ID)
        return error.value

    error = asyncio.run(scenario())
    assert (error.status, error.code) == (503, code)
    if retry_after:
        assert error.headers["Retry-After"] == retry_after


def test_server_error_maps_to_upstream_unavailable():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"message": "runtime unavailable"})

    async def scenario():
        async with _runtime(handler) as (runtime, _):
            with pytest.raises(AppError) as error:
                await runtime.plan(planner_request(), household_id=HOUSEHOLD_ID)
        return error.value

    error = asyncio.run(scenario())
    assert (error.status, error.code) == (503, "UPSTREAM_UNAVAILABLE")
    assert error.details == {"upstream_status": 500, "entry": "R02"}


def test_timeout_maps_to_upstream_timeout():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("too slow", request=request)

    async def scenario():
        async with _runtime(handler) as (runtime, _):
            with pytest.raises(AppError) as error:
                await runtime.plan(planner_request(), household_id=HOUSEHOLD_ID)
        return error.value

    error = asyncio.run(scenario())
    assert (error.status, error.code) == (503, "UPSTREAM_TIMEOUT")
    assert error.details == {"entry": "R02"}


def test_connection_error_maps_to_upstream_unavailable():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    async def scenario():
        async with _runtime(handler) as (runtime, _):
            with pytest.raises(AppError) as error:
                await runtime.plan(planner_request(), household_id=HOUSEHOLD_ID)
        return error.value

    error = asyncio.run(scenario())
    assert (error.status, error.code) == (503, "UPSTREAM_UNAVAILABLE")
    assert error.details == {"entry": "R02"}


def test_signature_matches_fixed_vector():
    """固定向量自测：AK/SK/时间/URL/头都写死，签名与独立实现算出的结果逐字一致。

    期望值由官方 SDK 的 V11 实现（agentarts.sdk.utils.signer_v11.V11Signer）以同一组
    固定输入手工计算后写死，用于交叉验证本模块自己实现的规范请求与密钥派生。
    """
    signed = v11_signed_headers(
        ak="test-ak",
        sk="test-sk",
        region="cn-north-4",
        method="POST",
        path="/runtimes/agentfridge/invocations",
        headers={
            "host": "agentarts.example.test",
            "content-type": "application/json",
            "accept": "application/json, text/event-stream",
            "x-sdk-content-sha256": "UNSIGNED-PAYLOAD",
            "X-HW-AgentGateway-User-Id": "platform-iam",
            "x-hw-agentarts-session-id": "3f2504e0-4f89-11d3-9a0c-0305e82c3301",
        },
        timestamp="20260101T000000Z",
    )
    assert signed["x-sdk-date"] == "20260101T000000Z"
    assert signed["Authorization"] == (
        "V11-HMAC-SHA256 Credential=test-ak/20260101/cn-north-4/apic, "
        "SignedHeaders=accept;content-type;host;x-hw-agentarts-session-id;"
        "x-hw-agentgateway-user-id;x-sdk-content-sha256;x-sdk-date, "
        "Signature=fa738c4321f5b21d38426e6bd2d37a85bcf403115965c72dec9ece53886e007d"
    )


def test_signature_changes_with_region_and_secret():
    """同一请求换区域或换 SK 都必须换签名，防止常量或漏参导致的假通过。"""
    base = {
        "ak": "test-ak",
        "sk": "test-sk",
        "region": "cn-north-4",
        "method": "POST",
        "path": INVOCATION_PATH,
        "headers": {"host": "agentarts.example.test"},
        "timestamp": "20260101T000000Z",
    }
    canonical = v11_signed_headers(**base)["Authorization"]
    other_region = v11_signed_headers(**{**base, "region": "cn-southwest-2"})["Authorization"]
    other_secret = v11_signed_headers(**{**base, "sk": "other-sk"})["Authorization"]
    assert canonical != other_region
    assert canonical != other_secret
    assert "/cn-southwest-2/apic" in other_region


def test_config_requires_endpoint_and_region_when_enabled():
    with pytest.raises(ValidationError, match="AF_AGENTARTS_ENDPOINT"):
        _settings(agentarts_endpoint=None)
    with pytest.raises(ValidationError, match="AF_AGENTARTS_REGION"):
        _settings(agentarts_region=None)
    with pytest.raises(ValidationError, match="HTTPS"):
        _settings(agentarts_endpoint="http://agentarts.example.test")
    disabled = _settings(agentarts_enabled=False, agentarts_endpoint=None, agentarts_region=None)
    assert disabled.agentarts_enabled is False
    assert isinstance(build_cloud_runtime(disabled), DisabledCloudRuntime)
    with pytest.raises(AppError) as error:
        AgentArtsCloudRuntime(disabled)
    assert error.value.code == "CONTRACT_NOT_ENABLED"
