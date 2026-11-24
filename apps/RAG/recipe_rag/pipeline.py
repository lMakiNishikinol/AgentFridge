from .files import atomic_text, read_jsonl, write_jsonl
from .models import RawRecipe, RecipeDocument, RagError
from .providers import Summarizer, Embeddings
from .store import RecipeStore


def summarize(settings, limit=None):
    raw = read_jsonl(settings.data_dir / "raw.jsonl", RawRecipe)
    if not raw:
        raise RagError("NO_RAW_RECIPES", "No crawled recipes; run crawl first", 422)
    path = settings.data_dir / "documents.jsonl"
    documents = {row.recipe_id: row for row in read_jsonl(path, RecipeDocument)}
    summary = Summarizer(settings)
    processed = 0
    try:
        for source in raw:
            previous = documents.get(source.recipe_id)
            if previous and previous.source.content_hash == source.source.content_hash and previous.summary_model == settings.summary_model:
                continue
            documents[source.recipe_id] = summary.summarize(source)
            write_jsonl(path, documents.values())
            processed += 1
            if limit is not None and processed >= limit:
                break
        atomic_text(settings.data_dir / "recipes.jsonl", "".join(row.recipe.model_dump_json() + "\n" for row in documents.values()))
        return {"summarized": processed, "total": len(documents)}
    finally:
        summary.close()


def index(settings, limit=None):
    documents = read_jsonl(settings.data_dir / "documents.jsonl", RecipeDocument)
    if not documents:
        raise RagError("NO_RECIPE_DOCUMENTS", "No normalized recipes; run summarize first", 422)
    store = RecipeStore(settings)
    embeddings = Embeddings(settings)
    indexed = 0
    skipped = 0
    try:
        for document in documents:
            previous = store.existing(document.recipe_id)
            if previous and previous["content_hash"] == document.content_hash and previous["source"] == document.source.model_dump(mode="json"):
                skipped += 1
                continue
            vector = embeddings.encode([document.recipe.embedding_text()])[0]
            store.upsert(document, vector)
            indexed += 1
            if limit is not None and indexed >= limit:
                break
        return {"indexed": indexed, "skipped": skipped, "rows": store.count(), "profile": settings.embedding_profile}
    finally:
        embeddings.close()
        store.close()
