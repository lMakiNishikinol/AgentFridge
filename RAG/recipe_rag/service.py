"""Two-stage retrieval: vector recall, cross-encoder rerank, relevance gate.

The gate exists because vector similarity cannot say "this collection has no
answer": measured top-1 cosine ranges overlap between answerable and
out-of-corpus requests, while rerank scores separate cleanly. When the reranker
is unavailable the service degrades to vector order and applies no gate, so an
upstream outage cannot silently empty every result.
"""
from contextlib import ExitStack
import logging

from .models import RagError, RetrievalInfo, SearchData
from .providers import Embeddings
from .rerank import Reranker
from .store import RecipeStore
from .nutrition import NutritionIndex

logger = logging.getLogger(__name__)


class RetrievalService:
    def __init__(self, settings):
        self.settings = settings
        self.resources = ExitStack()
        try:
            self.store = RecipeStore(settings)
            self.resources.callback(self.store.close)
            self.embeddings = Embeddings(settings)
            self.resources.callback(self.embeddings.close)
            self.reranker = Reranker(settings)
            self.resources.callback(self.reranker.close)
            self.nutrition = NutritionIndex(settings, self.store.client)
            self.nutrition_embeddings = Embeddings(settings, profile=self.nutrition.profile)
            self.resources.callback(self.nutrition_embeddings.close)
            self.nutrition_ready = False
        except Exception:
            self.resources.close()
            raise

    def close(self):
        self.resources.close()

    def search(self, request):
        vector = self.embeddings.encode([request.query], cache=False)[0]
        # Recall deeper than top_k so the reranker has something to reorder.
        recall_k = max(self.settings.recall_k, request.top_k)
        try:
            hits = self.store.search(request, vector, limit=recall_k).items
        except RagError:
            raise
        except Exception as exc:
            raise RagError("MILVUS_SEARCH_FAILED", "Milvus search failed; check service availability") from exc

        threshold = self.settings.min_relevance if request.min_relevance is None else request.min_relevance
        info = RetrievalInfo(recall_k=recall_k, recalled=len(hits), threshold=threshold)
        if hits and threshold is not None:
            try:
                scores = self.reranker.score(request.query, [hit.recipe.search_card() for hit in hits])
            except RagError as exc:
                logger.warning("rerank degraded to vector order: %s", exc.code)
                info = info.model_copy(update={"degraded": True, "threshold": None})
            else:
                order = sorted(range(len(hits)), key=lambda index: (-scores[index], hits[index].recipe_id))
                hits = [hits[index] for index in order]
                top_score = min(max(scores), 1.0)
                info = info.model_copy(update={"reranked": True, "top_score": top_score})
                if top_score < threshold:
                    info = info.model_copy(update={"rejected": True})
                    hits = []
        return SearchData(items=hits[:request.top_k], embedding_model=self.settings.embedding_model,
                          embedding_profile=self.settings.embedding_profile, retrieval=info)

    def ready(self):
        try:
            return {"rows": self.store.count(), "embedding_model": self.store.settings.embedding_model,
                    "embedding_profile": self.store.settings.embedding_profile,
                    "recall_k": self.settings.recall_k, "min_relevance": self.settings.min_relevance,
                    "rerank_model": self.settings.rerank_model}
        except Exception as exc:
            raise RagError("MILVUS_UNAVAILABLE", "Milvus is not ready") from exc

    def search_nutrition(self, request):
        try:
            if not self.nutrition_ready:
                self.nutrition.ensure_schema()
                self.nutrition_ready = True
            return self.nutrition.search(request, self.nutrition_embeddings)
        except RagError:
            raise
        except Exception as exc:
            raise RagError("NUTRITION_SEARCH_FAILED", "Nutrition retrieval is temporarily unavailable") from exc
