"""relay 客户端：B01 领取、续租、B06 回执与心跳。

只做 HTTP 与契约解析；重试、退避和对账策略在 ``connector_app.app`` 中。
"""

import httpx
from fridge_bridge.contracts import (
    ClaimInput,
    Delivery,
    Heartbeat,
    Renewal,
    ResultSubmission,
)
from pydantic import SecretStr

CLAIM_PATH = "/bridge/v1/commands/claim"
RENEW_PATH = "/bridge/v1/commands/{command_id}/renew"
RESULT_PATH = "/bridge/v1/commands/{command_id}/result"
HEARTBEAT_PATH = "/bridge/v1/heartbeats"


class RelayUnavailable(RuntimeError):
    """网络或响应格式不可用；调用方可退避重试。"""


class RelayRefused(RuntimeError):
    """relay 明确拒绝，带状态码与业务错误码。"""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(f"relay 拒绝（HTTP {status} {code}）：{message}")
        self.status = status
        self.code = code
        self.message = message


class RelayClient:
    def __init__(self, client: httpx.Client, token: SecretStr | str):
        self._client = client
        self._token = token.get_secret_value() if isinstance(token, SecretStr) else token

    def close(self) -> None:
        self._client.close()

    # ---- B01 领取 ----

    def claim(self, claim_id: str, consumer_id: str, wait_seconds: float, timeout: float):
        """返回投递或 None（204 表示长轮询窗口内无命令）。"""
        body = ClaimInput(claim_id=claim_id, consumer_id=consumer_id, wait_seconds=wait_seconds)
        data = self._request("POST", CLAIM_PATH, body.model_dump(mode="json"), timeout)
        if data is None:
            return None
        try:
            return Delivery.model_validate(data)
        except ValueError as exc:
            raise RelayUnavailable(f"relay 投递不符合契约：{exc.__class__.__name__}") from exc

    # ---- 续租 ----

    def renew(self, delivery: Delivery) -> dict:
        body = Renewal(
            execution_id=delivery.execution_id,
            delivery_attempt=delivery.delivery_attempt,
            lease_token=delivery.lease_token,
        )
        path = RENEW_PATH.format(command_id=delivery.command_id)
        return self._request("POST", path, body.model_dump(mode="json")) or {}

    # ---- B06 回执 ----

    def submit(self, command_id: str, submission: ResultSubmission) -> dict:
        path = RESULT_PATH.format(command_id=command_id)
        return self._request("POST", path, submission.model_dump(mode="json")) or {}

    # ---- 心跳 ----

    def heartbeat(
        self,
        *,
        consumer_id: str,
        capabilities: tuple[str, ...],
        backend_ready: bool,
        pending_results: int,
    ) -> dict:
        body = Heartbeat(
            consumer_id=consumer_id,
            capabilities=sorted(capabilities),
            backend_ready=backend_ready,
            pending_results=pending_results,
        )
        return self._request("POST", HEARTBEAT_PATH, body.model_dump(mode="json")) or {}

    # ---- 传输 ----

    def _request(self, method, path, json_body=None, timeout=None):
        headers = {"authorization": f"Bearer {self._token}"}
        try:
            response = self._client.request(
                method, path, json=json_body, headers=headers, timeout=timeout
            )
        except httpx.HTTPError as exc:
            raise RelayUnavailable(f"relay 不可达：{type(exc).__name__}") from exc
        return self._unwrap(response)

    @staticmethod
    def _unwrap(response: httpx.Response):
        if response.status_code == 204:
            return None
        try:
            body = response.json()
        except ValueError:
            raise RelayUnavailable(f"relay 响应不是 JSON（HTTP {response.status_code}）") from None
        if not isinstance(body, dict):
            raise RelayUnavailable("relay 响应不是 JSON 对象")
        error = body.get("error") or {}
        if response.status_code >= 400 or body.get("ok") is not True:
            raise RelayRefused(
                response.status_code,
                str(error.get("code") or "RELAY_ERROR"),
                str(error.get("message") or "relay 拒绝该请求"),
            )
        data = body.get("data")
        return data if isinstance(data, dict) else None
