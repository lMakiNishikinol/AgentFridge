"""Normalize and index completed crawler checkpoints with bounded model concurrency."""
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import UTC, datetime
import json
import time

from .files import atomic_json, atomic_text, read_jsonl, write_jsonl
from .models import RawRecipe, RecipeDocument, RagError
from .providers import Embeddings, Summarizer
from .regional import CUISINES, dish_key
from .store import RecipeStore


def normalize(settings, records):
    provider = Summarizer(settings)
    try:
        return provider.summarize_batch(records)
    finally:
        provider.close()


def process(settings, workers=4, batch_size=8, follow=False):
    if not 1 <= workers <= 8 or not 1 <= batch_size <= 10:
        raise ValueError("Use 1–8 workers and 1–10 recipes per batch")
    document_path = settings.data_dir / "documents.jsonl"
    documents = {d.recipe_id: d for d in read_jsonl(document_path, RecipeDocument)}
    report_path = settings.data_dir / "batch/processing-report.json"
    collection_report = settings.data_dir / "batch/collection-report.json"
    store = RecipeStore(settings)
    embeddings = Embeddings(settings)
    failed, indexed, errors, active = set(), set(), [], {}

    def save_report(finished=False):
        counts = Counter(d.recipe.cuisine for d in documents.values() if d.recipe.cuisine in CUISINES)
        report = {"updated_at": datetime.now(UTC).isoformat(), "finished": finished,
                  "normalized": len(documents), "regional_total": sum(counts.values()),
                  "unique_dishes": len({dish_key(d.recipe.name) for d in documents.values()}),
                  "cuisines": {c: counts[c] for c in CUISINES}, "milvus_rows": store.count(),
                  "indexed_this_run": len(indexed), "failed_ids": sorted(failed), "errors": errors,
                  "active_batches": len(active), "embedding_model": settings.embedding_model,
                  "embedding_profile": settings.embedding_profile, "summary_model": settings.summary_model}
        atomic_json(report_path, report)
        return report

    def persist_and_index(changed):
        write_jsonl(document_path, documents.values())
        atomic_text(settings.data_dir / "recipes.jsonl", "".join(d.recipe.model_dump_json() + "\n" for d in documents.values()))
        pending = []
        for document in changed:
            previous = store.existing(document.recipe_id)
            if not previous or previous["content_hash"] != document.content_hash or previous["source"] != document.source.model_dump(mode="json"):
                pending.append(document)
        for offset in range(0, len(pending), 10):
            batch = pending[offset:offset + 10]
            vectors = embeddings.encode([doc.recipe.embedding_text() for doc in batch])
            for document, vector in zip(batch, vectors, strict=True):
                store.upsert(document, vector)
                indexed.add(document.recipe_id)
        save_report()

    try:
        persist_and_index(list(documents.values()))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            while True:
                raw = read_jsonl(settings.data_dir / "raw.jsonl", RawRecipe)
                in_flight = {r.recipe_id for batch in active.values() for r in batch}
                pending = []
                for record in raw:
                    previous = documents.get(record.recipe_id)
                    if record.recipe_id not in failed | in_flight and (not previous or previous.source.content_hash != record.source.content_hash or previous.summary_model != settings.summary_model):
                        pending.append(record)
                while pending and len(active) < workers:
                    batch = pending[:batch_size]
                    pending = pending[batch_size:]
                    active[pool.submit(normalize, settings, batch)] = batch
                if active:
                    completed, _ = wait(active, timeout=1, return_when=FIRST_COMPLETED)
                    for future in completed:
                        batch = active.pop(future)
                        try:
                            changed = future.result()
                        except RagError as exc:
                            if exc.code in {"MODEL_AUTH_FAILED", "MODEL_ACCESS_DENIED", "MODEL_KEY_MISSING"}:
                                raise
                            failed.update(record.recipe_id for record in batch)
                            errors.append({"code": exc.code, "recipe_ids": [r.recipe_id for r in batch]})
                            save_report()
                            continue
                        documents.update((document.recipe_id, document) for document in changed)
                        persist_and_index(changed)
                else:
                    collecting = follow and collection_report.exists() and not json.loads(collection_report.read_text(encoding="utf-8"))["finished"]
                    if not pending and not collecting:
                        break
                    time.sleep(1)
        return save_report(finished=True)
    finally:
        embeddings.close()
        store.close()
