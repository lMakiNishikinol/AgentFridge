"""Auditable five-field exports and strict dataset/Milvus acceptance checks."""
from collections import Counter
import csv
from datetime import UTC, datetime
import io
import json

from .curation import identity_key
from .files import atomic_json, atomic_text, read_jsonl
from .models import RawRecipe, RecipeDocument, RagError
from .providers import validate_vector
from .regional import ALL_CUISINES, CUISINES, INTERNATIONAL, household_recipe
from .store import RecipeStore


def acceptance(settings):
    raw = {r.recipe_id: r for r in read_jsonl(settings.data_dir / "raw.jsonl", RawRecipe)}
    documents = read_jsonl(settings.data_dir / "documents.jsonl", RecipeDocument)
    regional = [d for d in documents if d.recipe.cuisine in CUISINES]
    international = [d for d in documents if d.recipe.cuisine in INTERNATIONAL]
    known = regional + international
    identities = json.loads((settings.data_dir / "batch/dish-identities.json").read_text(encoding="utf-8"))
    classification = json.loads((settings.data_dir / "batch/classification.json").read_text(encoding="utf-8"))
    keys = []
    home_review_path = settings.data_dir / "international/home-reviews.json"
    home_reviews = json.loads(home_review_path.read_text(encoding="utf-8")) if home_review_path.exists() else {}
    for document in known:
        source = raw.get(document.recipe_id)
        if source is None or source.source.content_hash != document.source.content_hash:
            raise RagError("DATASET_SOURCE_MISMATCH", "Normalized recipe does not match its crawl checkpoint", 409)
        if source.recipe.model_dump(exclude={"preference"}) != document.recipe.model_dump(exclude={"preference"}):
            raise RagError("DATASET_FACT_MISMATCH", "Normalized recipe changed source facts", 409)
        if not household_recipe(document.recipe)[0]:
            raise RagError("DATASET_QUALITY_FAILED", "Recipe failed household ingredient or completeness checks", 409)
        if document.recipe_id not in identities or document.recipe_id not in classification:
            raise RagError("DATASET_PROVENANCE_MISSING", "Canonical identity or cuisine evidence is missing", 409)
        keys.append(identity_key(identities[document.recipe_id]["canonical_name"]))
        if document.recipe.cuisine in INTERNATIONAL:
            from .international import ordinary_kitchen
            decision = home_reviews.get(document.recipe_id, {})
            if not ordinary_kitchen(document.recipe)[0] or not decision.get("suitable") or decision.get("content_hash") != source.source.content_hash:
                raise RagError("HOME_REVIEW_MISMATCH", "International recipe has no matching ordinary kitchen review", 409)
    if len(keys) != len(set(keys)):
        raise RagError("DATASET_DUPLICATES", "Dataset still contains duplicate canonical dishes", 409)
    counts = Counter(d.recipe.cuisine for d in regional)
    all_counts = Counter(d.recipe.cuisine for d in known)
    if len(regional) <= 500 or any(counts[c] == 0 for c in CUISINES):
        raise RagError("DATASET_TARGET_NOT_MET", "Need more than 500 distinct dishes covering all nine cuisines", 409)
    store = RecipeStore(settings)
    try:
        indexed = {row["recipe_id"]: row for row in store.export_rows()}
        if set(indexed) != {d.recipe_id for d in documents}:
            raise RagError("DATASET_INDEX_MISMATCH", "Milvus records and normalized documents differ", 409)
        for document in documents:
            row = indexed[document.recipe_id]
            if row["recipe"] != document.recipe.model_dump(mode="json") or row["document"] != document.model_dump(mode="json") or row["embedding_profile"] != settings.embedding_profile:
                raise RagError("DATASET_INDEX_MISMATCH", "Milvus recipe metadata differs from the source checkpoint", 409)
            validate_vector(row["embedding"], settings.embedding_dim)
    finally:
        store.close()
    export = settings.data_dir / "exports"
    for cuisine in ALL_CUISINES:
        selected = sorted((d for d in known if d.recipe.cuisine == cuisine), key=lambda d: d.recipe.name)
        atomic_text(export / "by-cuisine" / f"{cuisine}.jsonl", "".join(d.recipe.model_dump_json() + "\n" for d in selected))
    known.sort(key=lambda d: (ALL_CUISINES.index(d.recipe.cuisine), d.recipe.name))
    atomic_text(export / "home-recipes.jsonl", "".join(d.recipe.model_dump_json() + "\n" for d in known))
    atomic_text(export / "chinese-home-recipes.jsonl", "".join(d.recipe.model_dump_json() + "\n" for d in known if d.recipe.cuisine in CUISINES))
    atomic_text(export / "international-home-recipes.jsonl", "".join(d.recipe.model_dump_json() + "\n" for d in known if d.recipe.cuisine in INTERNATIONAL))
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(["cuisine", "name", "canonical_name", "site", "source_url", "category_url", "recipe_id"])
    for document in known:
        writer.writerow([document.recipe.cuisine, document.recipe.name, identities[document.recipe_id]["canonical_name"],
                         document.source.site, str(document.source.url), classification[document.recipe_id]["category_url"], document.recipe_id])
    atomic_text(export / "catalog.csv", "\ufeff" + stream.getvalue())
    report = {"verified_at": datetime.now(UTC).isoformat(), "target_met": True, "unique_regional_dishes": len(regional),
              "unique_international_dishes": len(international), "total_unique_dishes": len(known),
              "total_milvus_rows": len(indexed), "cuisines": {c: all_counts[c] for c in ALL_CUISINES},
              "sources": dict(Counter(d.source.site for d in known)), "embedding_model": settings.embedding_model,
              "embedding_dimension": settings.embedding_dim, "embedding_profile": settings.embedding_profile,
              "summary_model": settings.summary_model, "canonical_identity_model": settings.summary_model,
              "fact_preservation_checked": True, "all_vectors_validated": True,
              "export": str(export / "home-recipes.jsonl"), "catalog": str(export / "catalog.csv")}
    atomic_json(settings.data_dir / "batch/acceptance-report.json", report)
    return report
