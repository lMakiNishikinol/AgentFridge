from contextlib import ExitStack

from .providers import Embeddings
from .store import RecipeStore
from .models import RagError


class RetrievalService:
    def __init__(self, settings):
        self.resources = ExitStack()
        try:
            self.store = RecipeStore(settings)
            self.resources.callback(self.store.close)
            self.embeddings = Embeddings(settings)
            self.resources.callback(self.embeddings.close)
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
