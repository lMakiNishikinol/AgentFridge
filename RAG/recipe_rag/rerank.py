"""Cross-encoder reranking through the Bailian text-rerank endpoint.

One call per query over the recall set (default 20 documents). There is no
retry: the caller degrades to vector-only ordering instead, because a slow
reranker must never turn a retrieval request into a failure.
"""
import math

import httpx

from .models import RagError


class Reranker:
    def __init__(self, settings, client=None):
        self.settings = settings
        self.client = client or httpx.Client(timeout=settings.rerank_timeout, follow_redirects=False)

    def close(self):
        self.client.close()

    def score(self, query, documents):
        """Relevance score per document, aligned with the input order."""
        if not documents:
            return []
        key = self.settings.bailian_api_key
        if not key.get_secret_value():
            raise RagError("MODEL_KEY_MISSING", "Model API key is missing", 503)
        payload = {
            "model": self.settings.rerank_model,
            "input": {"query": query, "documents": documents},
            "parameters": {"return_documents": False, "top_n": len(documents)},
        }
        try:
            response = self.client.post(
                str(self.settings.rerank_url),
                headers={"Authorization": "Bearer " + key.get_secret_value()}, json=payload,
            )
        except httpx.HTTPError as exc:
            raise RagError("RERANK_UNAVAILABLE", "Rerank service request failed") from exc
        if response.status_code != 200:
            raise RagError("RERANK_UNAVAILABLE", f"Rerank service returned HTTP {response.status_code}")
        try:
            rows = response.json()["output"]["results"]
            if not isinstance(rows, list) or len(rows) != len(documents):
                raise ValueError("Rerank response length mismatch")
            if any(type(row["index"]) is not int for row in rows) or {
                row["index"] for row in rows
            } != set(range(len(documents))):
                raise ValueError("Rerank response index mismatch")
            scores = [0.0] * len(documents)
            for row in rows:
                raw_score = row["relevance_score"]
                if isinstance(raw_score, bool) or not isinstance(raw_score, (int, float, str)):
                    raise ValueError("Invalid relevance score type")
                score = float(raw_score)
                if not math.isfinite(score) or not 0 <= score <= 1:
                    raise ValueError("Invalid relevance score")
                scores[row["index"]] = score
            return scores
        except (KeyError, TypeError, ValueError, IndexError, OverflowError) as exc:
            raise RagError("RERANK_RESPONSE_INVALID", "Rerank response is incomplete or unordered") from exc
