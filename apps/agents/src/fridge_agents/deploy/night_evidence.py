"""⑤ 夜间证据批读取：按明确授权批次向后端取真实证据正文。

运行时不自造证据，也不直连数据库：`NightRequest.evidence_refs` 是 A 的本地调度
给定的授权集合，本模块只把这一批的正文取回来并交给 `build_night_handler` 校验。
"""

import os
from datetime import UTC, datetime, timedelta

import httpx

from fridge_agents.errors import AgentFailure

ENV_URL = "AGENTFRIDGE_NIGHT_EVIDENCE_URL"
ENV_TOKEN = "AGENTFRIDGE_NIGHT_EVIDENCE_TOKEN"
ENV_WINDOW_DAYS = "AGENTFRIDGE_NIGHT_WINDOW_DAYS"
DEFAULT_WINDOW_DAYS = 7


class BackendNightEvidence:
    """`POST {base}/v1/night/evidence` → NightEvidenceBatch 形状的 dict。"""

    def __init__(self, base_url: str, token: str, *, window_days: int = DEFAULT_WINDOW_DAYS,
                 client: httpx.Client | None = None, timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.window_days = window_days
        self.timeout = timeout
        self._client = client

    def __call__(self, request) -> dict:
        end = datetime.now(UTC)
        body = {
            "batch_id": request.batch_id,
            "context_id": request.context_id,
            "expected_profile_version": request.expected_profile_version,
            "evidence_refs": list(request.evidence_refs),
            # 批次窗口由这里给出：7 天滚动窗口是 ⑤ 的口径，跨度上限由后端再校验。
            "window_start": (end - timedelta(days=self.window_days)).isoformat().replace("+00:00", "Z"),
            "window_end": end.isoformat().replace("+00:00", "Z"),
        }
        client = self._client or httpx.Client(timeout=self.timeout)
        try:
            response = client.post(
                f"{self.base_url}/v1/night/evidence",
                json=body,
                headers={"Authorization": f"Bearer {self.token}"},
            )
        except httpx.HTTPError as exc:
            raise AgentFailure("NIGHT_EVIDENCE_UNAVAILABLE", "夜间证据批读取失败") from exc
        finally:
            if self._client is None:
                client.close()
        if response.status_code >= 400:
            raise AgentFailure(
                "NIGHT_EVIDENCE_UNAVAILABLE",
                f"夜间证据批读取返回 HTTP {response.status_code}",
            )
        payload = response.json()
        data = payload.get("data")
        if not isinstance(data, dict):
            raise AgentFailure("NIGHT_EVIDENCE_INVALID", "夜间证据批响应缺少 data")
        return data


def build_evidence_provider() -> BackendNightEvidence:
    """运行时装配入口：`AGENTFRIDGE_NIGHT_EVIDENCE_PROVIDER=...:build_evidence_provider`。"""
    base_url = os.environ.get(ENV_URL)
    token = os.environ.get(ENV_TOKEN, "")
    if not base_url or len(token) < 32:
        raise AgentFailure(
            "NIGHT_EVIDENCE_UNAVAILABLE",
            f"需要配置 {ENV_URL} 与至少 32 字符的 {ENV_TOKEN}",
        )
    raw_days = os.environ.get(ENV_WINDOW_DAYS, str(DEFAULT_WINDOW_DAYS)).strip()
    try:
        window_days = int(raw_days)
    except ValueError as exc:
        raise AgentFailure("NIGHT_EVIDENCE_UNAVAILABLE", f"{ENV_WINDOW_DAYS} 必须是整数") from exc
    if not 1 <= window_days <= 31:
        raise AgentFailure("NIGHT_EVIDENCE_UNAVAILABLE", f"{ENV_WINDOW_DAYS} 必须在 1—31 之间")
    return BackendNightEvidence(base_url, token, window_days=window_days)
