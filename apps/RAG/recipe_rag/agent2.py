"""High-code client; expose search as an agent2 tool from its own workflow."""
import httpx

from .api import SearchResponse
from .models import RagError, SearchRequest


class RecipeRagClient:
    def __init__(self, base_url, token, *, client=None):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.client = client or httpx.Client(timeout=60, follow_redirects=False)

    def close(self):
        self.client.close()

    def search(self, query, **filters):
        request = SearchRequest(query=query, **filters)
        try:
            response = self.client.post(self.base_url + "/v1/recipes/search", json=request.model_dump(mode="json"),
                                        headers={"Authorization": "Bearer " + self.token})
        except httpx.HTTPError as exc:
            raise RagError("RAG_NETWORK_ERROR", "Recipe RAG service is unreachable") from exc
        if response.status_code != 200:
            raise RagError("RAG_HTTP_ERROR", f"Recipe RAG service returned HTTP {response.status_code}", response.status_code)
        try:
            return SearchResponse.model_validate(response.json()).data
        except ValueError as exc:
            raise RagError("RAG_RESPONSE_INVALID", "Recipe RAG response does not match the agreed schema", 502) from exc
