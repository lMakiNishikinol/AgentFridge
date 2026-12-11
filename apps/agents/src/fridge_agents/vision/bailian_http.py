"""Direct, single-request Bailian transport for the device worker."""

import base64
import mimetypes
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter

import httpx

from fridge_agents.errors import AgentFailure
from fridge_agents.vision.providers import read_completion


class BailianHTTPProvider:
    mode = "live"

    def __init__(self, api_key: str, base_url: str, model: str, *, timeout: float = 120, connection_loader=None):
        url = httpx.URL(base_url)
        official = url.host in {
            "dashscope.aliyuncs.com", "dashscope-intl.aliyuncs.com", "dashscope-us.aliyuncs.com",
        } or url.host.endswith(".maas.aliyuncs.com")
        if url.scheme != "https" or not official or url.userinfo or url.query or url.fragment:
            raise ValueError("BAILIAN_BASE_URL must be an official HTTPS endpoint")
        if connection_loader is None and (not api_key or not model):
            raise ValueError("DASHSCOPE_API_KEY and the vision model must be configured")
        self._connection_loader = connection_loader
        self._endpoint = str(url).rstrip("/") + "/chat/completions"
        self._api_key = api_key
        self._model = model
        self._client = httpx.Client(
            timeout=httpx.Timeout(timeout, connect=10), follow_redirects=False,
        )
        self.diagnostics: dict = {}

    def close(self) -> None:
        self._client.close()

    def describe(self, image: Path, prompt):
        media_type = mimetypes.guess_type(image.name)[0]
        encoded = base64.b64encode(image.read_bytes()).decode("ascii")
        configured = self._connection_loader() if self._connection_loader else None
        model = configured["model"] if configured and configured.get("base_url") else self._model
        endpoint = configured["base_url"].rstrip("/") + "/chat/completions" if configured and configured.get("base_url") else self._endpoint
        key = configured["api_key"] if configured and configured.get("base_url") else self._api_key
        if not key:
            raise AgentFailure("MODEL_NOT_CONFIGURED", "请配置识图模型的 API 连接")
        body = {
            "model": model,
            "messages": [{"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": f"data:{media_type};base64,{encoded}"}},
                {"type": "text", "text": prompt.to_string()},
            ]}],
            "response_format": {"type": "json_object"},
        }
        self.diagnostics = {"requests": 1, "requested_model": model}
        started = perf_counter()
        try:
            response = self._client.post(
                endpoint, headers={"Authorization": f"Bearer {key}"},
                json=body,
            )
        except httpx.HTTPError as exc:
            self.diagnostics["transport_error"] = type(exc).__name__
            raise AgentFailure("BAILIAN_TRANSPORT_FAILED", type(exc).__name__) from exc
        finally:
            self.diagnostics["elapsed_s"] = perf_counter() - started
        self.diagnostics["http_status"] = response.status_code
        if not response.is_success:
            raise AgentFailure("BAILIAN_HTTP_ERROR", f"百炼返回 HTTP {response.status_code}")
        try:
            raw = response.json()
            choice = raw["choices"][0]
            content = choice["message"]["content"]
            self.diagnostics.update(
                request_id=raw.get("id"), model=raw.get("model"), usage=raw.get("usage"),
                finish_reason=choice.get("finish_reason"),
                content=content[:32768] if isinstance(content, str) else None,
                content_truncated=isinstance(content, str) and len(content) > 32768,
            )
        except (ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
            raise AgentFailure("INVALID_PROVIDER_RESPONSE", "百炼响应缺少完整结构") from exc
        return read_completion(raw, datetime.now(UTC))
