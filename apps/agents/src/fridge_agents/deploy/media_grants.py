"""R01 的媒体授权动态来源。

边缘端每个事件只签发一次裁剪图，`media_ref` 逐事件变化，静态登记表承载不了。
本模块按 `media_ref` 向后端服务端点取 `{url, sha256}`：授权仍然由后端（数据
所有者）签发，运行时只做查询与校验，不自行推断图片地址。
"""

import httpx

from fridge_agents.deploy.auth import MediaGrant
from fridge_agents.errors import AgentFailure


class BackendMediaGrants:
    """`GET {base}/api/v1/service/media/{media_ref}` → 授权条目。"""

    def __init__(self, base_url: str, token: str, *, client: httpx.Client | None = None, timeout: float = 20.0):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout
        self._client = client

    def __call__(self, media_ref: str) -> MediaGrant | None:
        client = self._client or httpx.Client(timeout=self.timeout)
        try:
            response = client.get(
                f"{self.base_url}/api/v1/service/media/{media_ref}",
                headers={"Authorization": f"Bearer {self.token}"},
            )
        except httpx.HTTPError as exc:
            raise AgentFailure("MEDIA_GRANT_UNAVAILABLE", "媒体授权查询失败") from exc
        finally:
            if self._client is None:
                client.close()
        if response.status_code == 404:
            return None
        if response.status_code >= 400:
            raise AgentFailure(
                "MEDIA_GRANT_UNAVAILABLE", f"媒体授权查询返回 HTTP {response.status_code}"
            )
        body = response.json()
        return MediaGrant(url=str(body["url"]), sha256=str(body["sha256"]).lower())
