"""Tavily Search/Extract 的真实联网端口；密钥只从环境变量读取。

`planning/web_recipes.py` 的 `WebRecipePort` 只描述"查一次、取一篇"的窄接口，
预算、来源校验与恢复都由 `WebExplorer` 负责。本模块只做四件事：

- 用 httpx 直连 Tavily REST（`/search`、`/extract`）；
- 把超时/网络错误/非 200 映射为 `SearchReply.status="unavailable"`，
  空结果映射为 `"no_hits"`，其余为 `"ok"` 并截断到 5 条命中；
- Extract 失败（非 200、失败列表、正文为空或超长）抛出异常，由
  `WebExplorer` 记为 `PORT_UNAVAILABLE`／`EXTRACT_BINDING_INVALID` 失败项；
- 密钥只读 `TAVILY_API_KEY`，不落代码、不进日志。

没有密钥时 Search 返回 `unavailable`、Extract 抛错，绝不伪造联网成功。
"""

import os
from datetime import UTC, datetime

import httpx
from fridge_bridge.contracts import digest

from fridge_agents.planning.meal_evidence import RecipeSnapshot
from fridge_agents.planning.web_recipes import SearchHit, SearchReply, WebExecutionContext

SEARCH_ENDPOINT = "https://api.tavily.com/search"
EXTRACT_ENDPOINT = "https://api.tavily.com/extract"
ENV_API_KEY = "TAVILY_API_KEY"
MAX_HITS = 5
MAX_CONTENT_CHARS = 20000
DEFAULT_TIMEOUT = 20.0


def _source_id(url: str) -> str:
    """稳定来源标识；同一 URL 在同一任务内复用同一 ID。"""
    return "web_" + digest({"url": url})[:40]


class TavilyWebClient:
    """`WebRecipePort` 的 Tavily 实现；构造不发网络。"""

    def __init__(
        self,
        api_key: str | None = None,
        *,
        client: httpx.Client | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        clock=lambda: datetime.now(UTC),
    ):
        self.api_key = (
            api_key if api_key is not None else os.environ.get(ENV_API_KEY, "")
        ).strip()
        self.client, self.timeout, self.clock = client, timeout, clock

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)

    def search(self, query: str, execution: WebExecutionContext) -> SearchReply:
        if not self.enabled:
            return SearchReply(status="unavailable")
        try:
            response = self._post(
                SEARCH_ENDPOINT,
                {
                    "query": query,
                    "max_results": MAX_HITS,
                    "search_depth": "basic",
                    "include_answer": False,
                    "include_raw_content": False,
                },
            )
        except httpx.HTTPError:
            return SearchReply(status="unavailable")
        if response.status_code != 200:
            return SearchReply(status="unavailable")
        try:
            body = response.json()
            raw_hits = body["results"]
            if not isinstance(raw_hits, list):
                raise TypeError("results 不是列表")
        except (ValueError, KeyError, TypeError):
            return SearchReply(status="unavailable")
        hits = []
        for item in raw_hits[:MAX_HITS]:
            if not isinstance(item, dict):
                continue
            url = item.get("url")
            if not isinstance(url, str) or not url.strip():
                continue
            title = item.get("title")
            try:
                hits.append(
                    SearchHit(
                        url=url.strip(),
                        title=(title.strip() if isinstance(title, str) and title.strip() else url.strip())[:255],
                    )
                )
            except ValueError:
                # 单条命中不合法不能拖垮整轮检索；坏 URL 由 WebExplorer 的
                # public_recipe_url 再筛一次。
                continue
        return SearchReply(status="ok" if hits else "no_hits", hits=hits)

    def extract(self, url: str, execution: WebExecutionContext) -> RecipeSnapshot:
        if not self.enabled:
            raise ValueError("TAVILY_NOT_CONFIGURED")
        try:
            response = self._post(
                EXTRACT_ENDPOINT,
                {"urls": [url], "extract_depth": "basic"},
            )
        except httpx.HTTPError as exc:
            raise ValueError("TAVILY_EXTRACT_UNAVAILABLE") from exc
        if response.status_code != 200:
            raise ValueError("TAVILY_EXTRACT_UNAVAILABLE")
        try:
            body = response.json()
            results = body["results"]
            if not isinstance(results, list) or not results:
                raise ValueError("TAVILY_EXTRACT_EMPTY")
            item = results[0]
            content = item["raw_content"] if isinstance(item, dict) else None
        except (ValueError, KeyError, TypeError) as exc:
            raise ValueError("TAVILY_EXTRACT_EMPTY") from exc
        if not isinstance(content, str) or not content.strip():
            raise ValueError("TAVILY_EXTRACT_EMPTY")
        content = content.strip()[:MAX_CONTENT_CHARS]
        # 请求时每篇只取一个 URL，命中项可能被 Tavily 规范化；绑定以请求的
        # URL 为准，WebExplorer 会核对 Extract 结果与请求的对应关系。
        return RecipeSnapshot(
            source_id=_source_id(url),
            url=url,
            content=content,
            content_hash=digest(content),
            retrieved_at=self.clock(),
        )

    def _post(self, endpoint: str, payload: dict) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self.api_key}"}
        if self.client is None:
            with httpx.Client(timeout=self.timeout) as client:
                return client.post(endpoint, json=payload, headers=headers)
        return self.client.post(
            endpoint, json=payload, headers=headers, timeout=self.timeout
        )
