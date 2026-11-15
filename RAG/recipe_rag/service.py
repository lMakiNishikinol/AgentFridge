from contextlib import ExitStack

from .providers import Embeddings
from .store import RecipeStore
from .models import RagError
from .nutrition import NutritionIndex


class RetrievalService:
    def __init__(self, settings):
        self.resources = ExitStack()
        try:
            self.store = RecipeStore(settings)
            self.resources.callback(self.store.close)
            self.embeddings = Embeddings(settings)
            self.resources.callback(self.embeddings.close)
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
        try:
            return self.store.search(request, vector)
        except RagError:
            raise
        except Exception as exc:
            raise RagError("MILVUS_SEARCH_FAILED", "Milvus search failed; check service availability") from exc

    def ready(self):
        try:
            return {"rows": self.store.count(), "embedding_model": self.store.settings.embedding_model,
                    "embedding_profile": self.store.settings.embedding_profile}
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
