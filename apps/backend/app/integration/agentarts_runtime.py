"""AgentArts 高代码运行时适配器。

只补"后端调用云端运行时"这一跳：按华为云 V11-HMAC-SHA256 对请求签名、
POST /runtimes/{agent}/invocations、兼容 application/json 与 text/event-stream、
上游异常映射为既有 AppError 风格。不注册路由、不建图、不写业务数据。

数据网关不接受 IAM bearer token（实测无论是项目级还是 unscoped 一律 401
Authentication failed!），唯一可用鉴权是 AK/SK 的 V11-HMAC-SHA256 请求签名，因此本模块
不再向 iam.{region}.myhuaweicloud.com 取 token。凭据只从环境变量
HUAWEICLOUD_SDK_AK / HUAWEICLOUD_SDK_SK 读取，不进入 Settings、日志或响应体。
单测全部使用 httpx.MockTransport 替身，不触网、不需要真实凭据。
"""

import hashlib
import hmac
import json
import logging
import os
import uuid
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from typing import Any, TypeVar
from urllib.parse import quote, unquote, urlsplit

import httpx
from fridge_bridge.runtime import (
    EntryResponse,
    NightRequest,
    PlannerRequest,
    ReviewerRequest,
    RuntimeResponse,
    correlate_runtime,
)
from pydantic import ValidationError

from app.core.config import Settings
from app.core.errors import AppError
from app.integration.ports import CloudRuntimePort, DisabledCloudRuntime

logger = logging.getLogger("agentfridge.agentarts")

# RUNTIME_INPUTS 的稳定入口键，与 packages/bridge-contracts 保持同一套字符串。
ENTRY_PLANNER = "R02"
ENTRY_REVIEW = "review"
ENTRY_NIGHT = "night"

# 数据网关要求每次调用带一个会话 id；任意新 UUID 即可，不需要预先创建 session，
# 缺这个头返回 400 Session ID not found。业务身份头参与签名，platform-iam 已在运行时
# 登记表 AGENTFRIDGE_DEV_REGISTRY 中登记。
SESSION_HEADER = "x-hw-agentarts-session-id"
GATEWAY_USER_HEADER = "X-HW-AgentGateway-User-Id"
GATEWAY_USER_ID = "platform-iam"

# V11-HMAC-SHA256 常量：credential scope 第三段固定字面量 apic；
# payload 不参与摘要，签名行固定填 UNSIGNED-PAYLOAD。
V11_ALGORITHM = "V11-HMAC-SHA256"
V11_SERVICE = "apic"
V11_UNSIGNED_PAYLOAD = "UNSIGNED-PAYLOAD"
V11_DATE_FORMAT = "%Y%m%dT%H%M%SZ"

# 上游状态码按既有错误码风格分开映射；未列出的 4xx/5xx 见 _status_error。
_UPSTREAM_ERRORS: dict[int, tuple[str, str]] = {
    401: ("UPSTREAM_UNAUTHORIZED", "云端运行时凭据无效或已过期"),
    403: ("UPSTREAM_FORBIDDEN", "云端运行时拒绝访问"),
    429: ("UPSTREAM_RATE_LIMITED", "云端运行时限流，请稍后重试"),
}

ResponseT = TypeVar("ResponseT", EntryResponse, RuntimeResponse)


def _iter_sse_data(text: str) -> Iterator[str]:
    """按 SSE 规范拼接单个事件的多行 data；注释行与其它字段忽略。"""
    buffer: list[str] = []
    for line in text.splitlines():
        if not line:
            if buffer:
                yield "\n".join(buffer)
                buffer.clear()
            continue
        if line.startswith(":"):
            continue
        field, _, value = line.partition(":")
        if field != "data":
            continue
        buffer.append(value[1:] if value.startswith(" ") else value)
    if buffer:
        yield "\n".join(buffer)


def _invalid_response(message: str, *, entry: str) -> AppError:
    return AppError(502, "UPSTREAM_RESPONSE_INVALID", message, details={"entry": entry})


def _json_object(response: httpx.Response, *, entry: str) -> dict[str, Any]:
    try:
        payload = response.json()
    except ValueError as exc:
        raise _invalid_response("云端运行时返回的不是合法 JSON", entry=entry) from exc
    if not isinstance(payload, dict):
        raise _invalid_response("云端运行时响应必须是 JSON 对象", entry=entry)
    return payload


def _final_sse_payload(text: str, *, entry: str) -> dict[str, Any]:
    """事件流可能逐帧推送中间态；只取最后一个 JSON 对象作为最终结果。"""
    final: dict[str, Any] | None = None
    for chunk in _iter_sse_data(text):
        if chunk.strip() == "[DONE]":
            break
        try:
            candidate = json.loads(chunk)
        except ValueError:
            continue
        if isinstance(candidate, dict):
            final = candidate
    if final is None:
        raise _invalid_response("事件流中没有可用的最终 JSON", entry=entry)
    return final


def _canonical_uri(path: str) -> str:
    """V11 规范 URI：解码后逐段百分号编码，结尾必须补 "/"（缺它网关重算即 401）。"""
    encoded = "/".join(quote(part, safe="~") for part in unquote(path).split("/"))
    return encoded if not encoded or encoded.endswith("/") else f"{encoded}/"


def _canonical_headers(headers: Mapping[str, str], names: list[str]) -> str:
    """规范头：名转小写、值去首尾空白、按已排序的名字逐行拼接，每行以 "\\n" 结尾。"""
    lowered = {name.lower(): value.strip() for name, value in headers.items()}
    return "".join(f"{name}:{lowered.get(name, '')}\n" for name in names)


def _hkdf_signing_key(ak: str, sk: str, info: str, *, length: int = 32) -> str:
    """华为 V11 的派生密钥：salt=AK、IKM=SK、info=credential scope，输出十六进制串。

    注意这不是 RFC 5869 的 HKDF：盐是 AK 字面量而不是随机串，且结果以十六进制字符串
    形式再作为下一层 HMAC 的 key。
    """
    prk = hmac.new(ak.encode(), sk.encode(), hashlib.sha256).digest()
    okm = b""
    block = b""
    for counter in range(1, (length + 32) // 32 + 1):
        block = hmac.new(prk, block + info.encode() + bytes([counter]), hashlib.sha256).digest()
        okm += block
    return okm[:length].hex()


def v11_signed_headers(
    *,
    ak: str,
    sk: str,
    region: str,
    method: str,
    path: str,
    headers: Mapping[str, str],
    timestamp: str,
) -> dict[str, str]:
    """按 V11-HMAC-SHA256 签名，返回可直接发送的请求头（补 x-sdk-date 与 Authorization）。

    canonical query string 恒为空：数据网关可能重写/丢弃 query，任何参与签名的 query
    都会让它重算的规范请求对不上（实测 401），所以这里既不接收也不拼接 query；
    调用方必须保证实际请求 URL 也不带 query。payload 不参与摘要，固定 UNSIGNED-PAYLOAD。
    """
    signed = dict(headers)
    signed["x-sdk-date"] = timestamp
    # SignedHeaders 用字典序的小写名，分号连接；规范头也按同一顺序排列。
    names = sorted(name.lower() for name in signed)
    canonical_request = "\n".join(
        (
            method.upper(),
            _canonical_uri(path),
            "",
            _canonical_headers(signed, names),
            ";".join(names),
            V11_UNSIGNED_PAYLOAD,
        )
    )
    scope = f"{timestamp[:8]}/{region}/{V11_SERVICE}"
    string_to_sign = "\n".join(
        (
            V11_ALGORITHM,
            timestamp,
            scope,
            hashlib.sha256(canonical_request.encode()).hexdigest(),
        )
    )
    signature = hmac.new(
        _hkdf_signing_key(ak, sk, scope).encode(), string_to_sign.encode(), hashlib.sha256
    ).hexdigest()
    signed["Authorization"] = (
        f"{V11_ALGORITHM} Credential={ak}/{scope}, "
        f"SignedHeaders={';'.join(names)}, Signature={signature}"
    )
    return signed


class AgentArtsCloudRuntime:
    """CloudRuntimePort 的 AgentArts 高代码实现。

    httpx.AsyncClient 可注入：单测传替身客户端，进程组装传复用工连接池的客户端。
    实例与事件循环同生命周期；签名不需要缓存，每次请求现场计算。
    """

    def __init__(self, settings: Settings, *, client: httpx.AsyncClient | None = None) -> None:
        if not settings.agentarts_enabled:
            raise AppError(503, "CONTRACT_NOT_ENABLED", "AgentArts 运行时尚未启用")
        if not settings.agentarts_endpoint or not settings.agentarts_region:
            raise AppError(503, "CONTRACT_NOT_ENABLED", "AgentArts 运行时缺少端点或区域配置")
        self._settings = settings
        self._client = client
        self._owns_client = False

    async def plan(
        self,
        request: PlannerRequest,
        *,
        household_id: str | None = None,
        input_version: int | None = None,
    ) -> EntryResponse:
        scope = self._scope(ENTRY_PLANNER, request, household_id, input_version)
        payload = await self.invoke(
            ENTRY_PLANNER,
            {"scope": scope, "request": request.model_dump(mode="json")},
        )
        return self._decode(EntryResponse, payload, request, entry=ENTRY_PLANNER)

    async def review(
        self, request: ReviewerRequest, *, household_id: str | None = None
    ) -> RuntimeResponse:
        scope = self._scope(ENTRY_REVIEW, request, household_id, None)
        payload = await self.invoke(
            ENTRY_REVIEW,
            {"scope": scope, "request": request.model_dump(mode="json")},
        )
        return self._decode(RuntimeResponse, payload, request, entry=ENTRY_REVIEW)

    async def night(
        self, request: NightRequest, *, household_id: str | None = None
    ) -> RuntimeResponse:
        scope = self._scope(ENTRY_NIGHT, request, household_id, None)
        payload = await self.invoke(
            ENTRY_NIGHT,
            {"scope": scope, "request": request.model_dump(mode="json")},
        )
        return self._decode(RuntimeResponse, payload, request, entry=ENTRY_NIGHT)

    async def invoke(self, entry: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        """调用单个入口，返回上游原始 JSON 对象；DTO 校验由调用方按入口完成。

        session id 在一次调用内固定（含其内部重试），不同业务调用各自新建，绝不跨调用复用。
        """
        ak, sk = self._credentials()
        url = self._invocation_url()
        parsed = urlsplit(url)
        session_id = str(uuid.uuid4())
        body = json.dumps({"input": dict(payload), "entry": entry}, ensure_ascii=False)
        headers = v11_signed_headers(
            ak=ak,
            sk=sk,
            region=self._settings.agentarts_region or "",
            method="POST",
            path=parsed.path,
            headers={
                "host": parsed.netloc,
                "content-type": "application/json",
                "accept": "application/json, text/event-stream",
                "x-sdk-content-sha256": V11_UNSIGNED_PAYLOAD,
                GATEWAY_USER_HEADER: GATEWAY_USER_ID,
                SESSION_HEADER: session_id,
            },
            timestamp=datetime.now(UTC).strftime(V11_DATE_FORMAT),
        )
        try:
            response = await self._http().post(
                url,
                content=body.encode(),
                headers=headers,
                timeout=self._settings.agentarts_timeout,
            )
        except httpx.TimeoutException as exc:
            raise self._timeout_error(entry) from exc
        except httpx.HTTPError as exc:
            raise self._connection_error(entry) from exc
        if response.status_code >= 400:
            raise self._status_error(response.status_code, response, entry=entry)
        if "text/event-stream" in response.headers.get("content-type", "").lower():
            return _final_sse_payload(response.text, entry=entry)
        return _json_object(response, entry=entry)

    async def aclose(self) -> None:
        if self._client is not None and self._owns_client:
            await self._client.aclose()
        self._client = None
        self._owns_client = False

    def _decode(
        self,
        model: type[ResponseT],
        payload: Mapping[str, Any],
        request: PlannerRequest | ReviewerRequest | NightRequest,
        *,
        entry: str,
    ) -> ResponseT:
        try:
            response = model.model_validate(payload)
            # 响应必须回绑本次请求的任务与调用身份，否则不得当作本轮结果。
            correlate_runtime(request, response)
        except (ValidationError, ValueError) as exc:
            raise _invalid_response("云端运行时响应不符合接口契约", entry=entry) from exc
        return response

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(follow_redirects=False)
            self._owns_client = True
        return self._client

    def _invocation_url(self) -> str:
        """调用地址固定为 {endpoint}/runtimes/{agent}/invocations，绝不带 query。"""
        endpoint = (self._settings.agentarts_endpoint or "").rstrip("/")
        return f"{endpoint}/runtimes/{self._settings.agentarts_agent}/invocations"

    def _scope(
        self,
        entry: str,
        request: PlannerRequest | ReviewerRequest | NightRequest,
        household_id: str | None,
        input_version: int | None,
    ) -> dict[str, Any]:
        """组装云端要求的 scope：显式入参优先，其次是单家庭 MVP 的配置归属家庭。

        两处都拿不到就明确报 422，绝不用占位家庭兜底——否则云端会把请求算到别人的家里。
        """
        household = household_id or self._settings.connector_household_id
        if not household:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                "云端调用缺少 household_id",
                details={"entry": entry},
            )
        scope: dict[str, Any] = {"household_id": household, "task_id": request.task_id}
        if input_version is not None:
            scope["input_version"] = input_version
        return scope

    @staticmethod
    def _credentials() -> tuple[str, str]:
        """AK/SK 只从环境变量读；缺任一项都拒绝发请求，不降级成其它鉴权方式。"""
        access = os.environ.get("HUAWEICLOUD_SDK_AK")
        secret = os.environ.get("HUAWEICLOUD_SDK_SK")
        if not access or not secret:
            raise AppError(
                503,
                "UPSTREAM_CREDENTIALS_MISSING",
                "未配置 HUAWEICLOUD_SDK_AK/SK，无法签名云端运行时请求",
            )
        return access, secret

    def _status_error(self, status: int, response: httpx.Response, *, entry: str) -> AppError:
        logger.warning(
            "agentarts_upstream_status",
            extra={"upstream_status": status, "entry": entry},
        )
        code, message = _UPSTREAM_ERRORS.get(status, ("", ""))
        if not code:
            if 500 <= status < 600:
                code, message = "UPSTREAM_UNAVAILABLE", "云端运行时暂不可用"
            else:
                code, message = "UPSTREAM_REJECTED", "云端运行时拒绝了请求"
        headers: dict[str, str] = {}
        retry_after = (response.headers.get("Retry-After") or "").strip()
        if status == 429 and retry_after.isdigit():
            headers["Retry-After"] = retry_after
        return AppError(
            503,
            code,
            message,
            details={"upstream_status": status, "entry": entry},
            headers=headers,
        )

    @staticmethod
    def _timeout_error(entry: str) -> AppError:
        return AppError(503, "UPSTREAM_TIMEOUT", "云端运行时响应超时", details={"entry": entry})

    @staticmethod
    def _connection_error(entry: str) -> AppError:
        return AppError(503, "UPSTREAM_UNAVAILABLE", "云端运行时连接失败", details={"entry": entry})


def build_cloud_runtime(
    settings: Settings, *, client: httpx.AsyncClient | None = None
) -> CloudRuntimePort:
    """按配置返回真实实现或既有占位实现；在进程组装期调用，不在请求路径联网。"""
    if not settings.agentarts_enabled:
        return DisabledCloudRuntime()
    return AgentArtsCloudRuntime(settings, client=client)


__all__ = [
    "ENTRY_NIGHT",
    "ENTRY_PLANNER",
    "ENTRY_REVIEW",
    "AgentArtsCloudRuntime",
    "build_cloud_runtime",
    "v11_signed_headers",
]
