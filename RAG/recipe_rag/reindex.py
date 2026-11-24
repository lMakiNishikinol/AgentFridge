"""Re-embed an existing collection into the configured one.

Needed whenever the retrieval-card template changes: `embedding_profile` is part
of the collection identity, so the store refuses to reuse a collection built from
another text format and the snapshot exporter refuses to read it. Documents are
copied verbatim; only the vector is recomputed.
"""
from .models import RagError, RecipeDocument
from .providers import Embeddings
from .store import RecipeStore, open_milvus


def reindex(settings, source):
    if source == settings.collection:
        raise RagError("REINDEX_SELF", "Source and target collection must differ", 409)
    reader = open_milvus(settings)
    try:
        if not reader.has_collection(source):
            raise RagError("MILVUS_COLLECTION_MISSING", "Source collection does not exist", 404)
        documents = []
        iterator = reader.query_iterator(source, batch_size=200, output_fields=["document"])
        try:
            while True:
                batch = iterator.next()
                if not batch:
                    break
                documents.extend(RecipeDocument.model_validate(row["document"]) for row in batch)
        finally:
            iterator.close()
    finally:
        reader.close()

    target = RecipeStore(settings)
    embeddings = Embeddings(settings)
    try:
        written = 0
        for offset in range(0, len(documents), 10):
            batch = documents[offset : offset + 10]
            vectors = embeddings.encode([document.recipe.search_card() for document in batch])
            for document, vector in zip(batch, vectors):
                target.upsert(document, vector)
                written += 1
        return {"source": source, "target": settings.collection, "rows": written,
                "profile": settings.embedding_profile, "rows_in_target": target.count()}
    finally:
        embeddings.close()
        target.close()
