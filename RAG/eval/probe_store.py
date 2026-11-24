"""Corpus and store health probe: size, field coverage, duplication, text shape.

No LLM cost. Run this before trusting any retrieval score.

    uv run --locked python eval/probe_store.py
"""
import collections
import json

from common import load_env, render_recipe, write_report

load_env()

from recipe_rag.config import Settings  # noqa: E402
from recipe_rag.models import Recipe  # noqa: E402
from recipe_rag.store import RecipeStore  # noqa: E402


def main():
    settings = Settings.from_env()
    store = RecipeStore(settings)
    rows = store.client.query(
        settings.collection,
        filter="",
        output_fields=["recipe_id", "recipe", "source"],
        limit=16384,
    )
    store.close()

    names = collections.Counter()
    signatures = collections.Counter()
    cuisines = collections.Counter()
    tastes = collections.Counter()
    sites = collections.Counter()
    gaps = collections.Counter()
    card_chars, step_counts, material_counts = [], [], []
    missing_amount = total_material = 0

    for row in rows:
        recipe = Recipe.model_validate(row["recipe"])
        names[recipe.name] += 1
        cuisines[recipe.cuisine or "<none>"] += 1
        sites[row["source"]["site"]] += 1
        tastes.update(recipe.preference)
        step_counts.append(len(recipe.step))
        material_counts.append(len(recipe.materials))
        for item in recipe.materials:
            total_material += 1
            missing_amount += 0 if item.amount else 1
        gaps["no_cuisine"] += 0 if recipe.cuisine else 1
        gaps["no_preference"] += 0 if recipe.preference else 1
        gaps["thin_steps"] += 1 if sum(len(s) for s in recipe.step) < 60 else 0
        card_chars.append(len(recipe.embedding_text().encode()))
        signatures[(recipe.name.strip(), tuple(sorted(m.name.strip() for m in recipe.materials)))] += 1

    card_chars.sort()
    report = {
        "collection": settings.collection,
        "rows": len(rows),
        "cuisine_count": len(cuisines),
        "cuisines": dict(cuisines.most_common()),
        "sources": dict(sites.most_common()),
        "taste_coverage": dict(tastes.most_common()),
        "duplicates": {
            "exact_name": sum(c - 1 for c in names.values() if c > 1),
            "name_plus_materials": sum(c - 1 for c in signatures.values() if c > 1),
        },
        "field_gaps": dict(gaps),
        "missing_material_amount_ratio": round(missing_amount / max(1, total_material), 4),
        "steps_per_recipe": {
            "mean": round(sum(step_counts) / len(step_counts), 2),
            "p50": sorted(step_counts)[len(step_counts) // 2],
            "max": max(step_counts),
        },
        "materials_per_recipe": {
            "mean": round(sum(material_counts) / len(material_counts), 2),
            "p50": sorted(material_counts)[len(material_counts) // 2],
            "max": max(material_counts),
        },
        # search_card() is what Bailian vectorizes since af_recipes_v2; the full
        # recipe only travels as context, so a long card is the thing to watch.
        "search_card_bytes": {
            "p50": card_chars[len(card_chars) // 2],
            "p90": card_chars[int(len(card_chars) * 0.9)],
            "max": card_chars[-1],
            "over_200": sum(1 for size in card_chars if size > 200),
        },
        "rendered_context_bytes_p50": sorted(
            len(render_recipe(Recipe.model_validate(row["recipe"]).model_dump(mode="json")).encode())
            for row in rows
        )[len(rows) // 2],
    }
    path = write_report("store_probe.json", report)
    print(json.dumps({key: value for key, value in report.items() if key != "cuisines"},
                     ensure_ascii=True, indent=1))
    print("wrote", path)


if __name__ == "__main__":
    main()
