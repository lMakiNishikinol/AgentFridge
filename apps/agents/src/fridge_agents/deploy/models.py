"""模型出网适配：用 HTTPS 替代原 Windows 百炼 CLI。

行为对齐 `analysis/rag/bailian_bridge.mjs`：相同端点限制、相同请求体、相同错误码。
识图复用 `vision.providers.read_completion`，不复制响应校验逻辑。
"""

import base64
import re
from datetime import UTC, datetime
from pathlib import Path

import httpx
from langchain_core.prompt_values import ChatPromptValue

from fridge_agents.errors import AgentFailure
from fridge_agents.vision.providers import ProviderReply, read_completion

# 与 bailian_bridge.mjs 相同的出网限制：只允许官方北京业务空间域名。
ALLOWED_HOST = re.compile(
    r"^([a-z0-9-]+\.cn-beijing\.maas\.aliyuncs\.com|dashscope\.aliyuncs\.com)$"
)
CHAT_PATH = "/compatible-mode/v1/chat/completions"
EMBED_PATH = "/api/v1/services/embeddings/text-embedding/text-embedding"
EMBED_MODEL = "qwen3.7-text-embedding-flash"
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_TEXTS = 20
MAX_TEXT_CHARS = 8000

# 媒体链路按文件头判断真实格式：边缘端可能给 PNG/WebP，文件名不可信。
IMAGE_SIGNATURES = (
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)

STATUS_ERRORS = {
    400: ("INVALID_MODEL_REQUEST", "模型参数不受支持或请求无效"),
    401: ("AUTH_FAILED", "模型认证无效或已过期"),
    403: ("ACCESS_DENIED", "账号无权调用该模型"),
    404: ("MODEL_NOT_AVAILABLE", "当前业务空间或地域没有该模型接口"),
    429: ("RATE_LIMITED", "调用限流或账号配额不足"),
}


def image_mime(data: bytes) -> str:
    """按文件头返回识图 data URL 使用的 MIME，不用文件名推断。"""
    for signature, mime in IMAGE_SIGNATURES:
        if data.startswith(signature):
            return mime
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    raise AgentFailure("IMAGE_FORMAT_UNSUPPORTED", "识图输入不是受支持的 JPEG/PNG/WebP/GIF 图片")


def service_origin(base_url: str) -> str:
    """校验模型地址并返回 origin，与桥接脚本同样拒绝非官方域名。"""
    try:
        parsed = httpx.URL(base_url)
    except (httpx.InvalidURL, TypeError) as exc:
        raise AgentFailure("ENDPOINT_UNSUPPORTED", "模型地址格式无效") from exc
    if parsed.scheme != "https" or not parsed.host or parsed.userinfo or parsed.query:
        raise AgentFailure("ENDPOINT_UNSUPPORTED", "模型地址必须是无凭据、无查询串的 https 域名")
    if not ALLOWED_HOST.match(parsed.host):
        raise AgentFailure("ENDPOINT_UNSUPPORTED", "首版仅支持官方北京业务空间或官方北京域名")
    return f"https://{parsed.host}"


def _post(client: httpx.Client, url: str, api_key: str, body: dict, timeout: float) -> dict:
    try:
        response = client.post(
            url,
            json=body,
            timeout=timeout,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        )
    except httpx.TimeoutException as exc:
        raise AgentFailure("MODEL_TIMEOUT", "模型接口调用超时") from exc
    except httpx.HTTPError as exc:
        raise AgentFailure("MODEL_HTTP_ERROR", "模型接口网络连接失败") from exc
    if response.status_code >= 400:
        code, message = STATUS_ERRORS.get(
            response.status_code, ("MODEL_HTTP_ERROR", f"模型接口返回 HTTP {response.status_code}")
        )
        raise AgentFailure(code, message)
    try:
        data = response.json()
    except ValueError as exc:
        raise AgentFailure("MODEL_API_ERROR", "模型接口响应不是有效 JSON") from exc
    if not isinstance(data, dict) or data.get("code") or data.get("error"):
        raise AgentFailure("MODEL_API_ERROR", "模型接口返回错误对象")
    return data


class HttpVisionProvider:
    """与 BailianCLIProvider 同协议：同模型校验、同失败码、同 `read_completion` 解析。"""

    mode = "live"

    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        model: str = "qwen3.8-flash",
        client: httpx.Client | None = None,
        timeout: float = 120.0,
    ):
        self.origin = service_origin(base_url)
        self.api_key, self.model, self.timeout = api_key, model, timeout
        self._client = client

    def describe(self, image: Path, prompt: ChatPromptValue) -> ProviderReply:
        image = Path(image)
        try:
            raw = image.read_bytes()
        except OSError as exc:
            raise AgentFailure("MEDIA_READ_FAILED", "识图输入图片不可读") from exc
        if len(raw) > MAX_IMAGE_BYTES:
            raise AgentFailure("IMAGE_TOO_LARGE", "识图输入图片超过 5 MiB")
        data_url = f"data:{image_mime(raw)};base64," + base64.b64encode(raw).decode()
        from fridge_agents.deploy.model_connections import remote_connection
        configured = remote_connection("vision")
        model = configured["model"] if configured else self.model
        endpoint = configured["base_url"].rstrip("/") + "/chat/completions" if configured else f"{self.origin}{CHAT_PATH}"
        key = configured["api_key"] if configured else self.api_key
        body = {
            "model": model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": data_url}},
                        {"type": "text", "text": prompt.to_string()},
                    ],
                }
            ],
            "stream": False,
            "temperature": 0.1,
            "max_tokens": 1500,
        }
        client = self._client or httpx.Client()
        try:
            raw = _post(client, endpoint, key, body, self.timeout)
        finally:
            if self._client is None:
                client.close()
        reply = read_completion(raw, datetime.now(UTC))
        if not configured and reply.model != self.model:
            raise AgentFailure("MODEL_MISMATCH", "返回模型与指定模型不一致")
        return reply


class BailianHttpConnection:
    """与 `BailianConnection` 同接口（inspect / chat / embed），把子进程换成 HTTPS。"""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        client: httpx.Client | None = None,
        timeout: float = 120.0,
    ):
        self.origin = service_origin(base_url)
        self.api_key, self.timeout = api_key, timeout
        self._client = client

    def call(self, action: str, **payload) -> dict:
        expected = payload.pop("expected_endpoint", None)
        if expected and expected != self.origin:
            raise AgentFailure("CONNECTION_CHANGED", "模型地址在本次运行中发生变化")
        if action == "inspect":
            return {
                "authenticated": True,
                "endpoint": self.origin,
                "credential_source": "environment",
            }
        if action == "chat":
            return self._chat(payload)
        if action == "embed":
            return self._embed(payload)
        raise AgentFailure("BAILIAN_BRIDGE_FAILED", f"不支持的模型动作 {action}")

    def inspect(self) -> dict:
        return self.call("inspect")

    def _chat(self, payload: dict) -> dict:
        messages, model = payload.get("messages"), payload.get("model")
        if not isinstance(messages, list) or not messages or not isinstance(model, str):
            raise AgentFailure("BAILIAN_BRIDGE_FAILED", "chat 需要 model 与 messages")
        body = {
            "model": model,
            "messages": messages,
            "stream": False,
            "temperature": payload.get("temperature", 0.1),
            "max_tokens": payload.get("max_tokens", 1500),
        }
        return self._post(CHAT_PATH, body)

    def _embed(self, payload: dict) -> dict:
        texts, text_type = payload.get("texts"), payload.get("text_type")
        model, dimensions = payload.get("model"), payload.get("dimensions")
        if model != EMBED_MODEL:
            raise AgentFailure("INVALID_MODEL_REQUEST", f"向量模型必须是 {EMBED_MODEL}")
        if type(dimensions) is not int or dimensions <= 0:
            raise AgentFailure("INVALID_MODEL_REQUEST", "向量维度必须是正整数")
        if text_type not in {"document", "query"}:
            raise AgentFailure("INVALID_MODEL_REQUEST", "text_type 只能是 document 或 query")
        if (
            not isinstance(texts, list)
            or not 1 <= len(texts) <= MAX_TEXTS
            or any(not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT_CHARS for text in texts)
        ):
            raise AgentFailure("INVALID_MODEL_REQUEST", "向量文本数量或长度不符合要求")
        parameters = {"dimension": dimensions, "text_type": text_type}
        if text_type == "query" and payload.get("instruct"):
            parameters["instruct"] = payload["instruct"]
        body = {"model": model, "input": {"texts": texts}, "parameters": parameters}
        return self._post(EMBED_PATH, body)

    def _post(self, path: str, body: dict) -> dict:
        client = self._client or httpx.Client()
        try:
            return _post(client, f"{self.origin}{path}", self.api_key, body, self.timeout)
        finally:
            if self._client is None:
                client.close()
