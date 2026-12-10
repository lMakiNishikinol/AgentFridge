"""High-code client for optional nutrition suggestions in the catalog workflow."""

from typing import Literal

import httpx
from pydantic import Field

from fridge_bridge.nutrition_rag import (
    NutritionHit, NutritionIdentity, NutritionSearchRequest, NutritionSearchResponse, nutrition_catalog_id,
)
from fridge_agents.analysis.schemas import Catalog, Model


class NutritionSuggestion(NutritionIdentity):
    score: float


class NutritionSuggestions(Model):
    status: Literal["ok", "unavailable"]
    items: list[NutritionSuggestion] = Field(default_factory=list)


class NutritionRagClient:
    def __init__(self, base_url: str, token: str, catalog: Catalog, *, allow_http: bool = False):
        try:
            url = httpx.URL(base_url)
        except httpx.InvalidURL as exc:
            raise ValueError("营养 RAG URL 格式无效") from exc
        local_http = url.scheme == "http" and url.host in {"127.0.0.1", "localhost", "::1"}
        plain_http_allowed = allow_http or local_http
        if ((url.scheme != "https" and not (url.scheme == "http" and plain_http_allowed))
                or not url.host or url.userinfo or url.query or url.fragment):
            raise ValueError("营养 RAG URL 须为 HTTPS 或本机 HTTP，且不带凭据、查询参数、片段")
        if len(token) < 32:
            raise ValueError("请在运行环境设置 RAG_API_TOKEN")
        if catalog.mode != "reference" or not catalog.nutrition:
            raise ValueError("营养 RAG 需要非空的正式参考目录")
        self._url = str(url).rstrip("/") + "/v1/nutrition/search"
        self._token = token
        self._records = {
            item.record_id: NutritionIdentity(record_id=item.record_id, food_name=item.food_name,
                                              food_state=item.food_state, aliases=item.aliases)
            for item in catalog.nutrition
        }
        self._catalog_id = nutrition_catalog_id(self._records.values())

    def suggest(self, food_name, food_state) -> NutritionSuggestions:
        try:
            request = NutritionSearchRequest(query=food_name, food_state=food_state,
                                             catalog_id=self._catalog_id, catalog_size=len(self._records))
            with httpx.Client(timeout=15, follow_redirects=False, trust_env=False) as client:
                response = client.post(self._url, json=request.model_dump(mode="json"),
                                       headers={"Authorization": "Bearer " + self._token})
                response.raise_for_status()
                hits = NutritionSearchResponse.model_validate_json(response.content).data
            if len(hits) > request.top_k or len({hit.record_id for hit in hits}) != len(hits):
                raise ValueError("Unexpected nutrition hit count")
            return NutritionSuggestions(status="ok", items=[self._resolve(hit, food_state) for hit in hits])
        except (httpx.HTTPError, ValueError, KeyError):
            return NutritionSuggestions(status="unavailable")

    def _resolve(self, hit: NutritionHit, food_state):
        record = self._records[hit.record_id]
        if food_state is not None and record.food_state != food_state:
            raise ValueError("Nutrition hit does not match the requested food state")
        return NutritionSuggestion(**record.model_dump(), score=hit.score)
