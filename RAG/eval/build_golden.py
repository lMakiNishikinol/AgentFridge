"""One-off authoring tool for eval/golden_questions.json.

Questions and reference answers are generated from a sampled recipe, so the
reference is grounded in corpus content rather than written from outside. That
also means both halves share the recipe's wording: hit@5 measured on this set is
an upper bound, not the online distribution. Keep the generated file under
version control and hand-curate it over time instead of regenerating it, or runs
stop being comparable.

    uv run --locked --env-file .env python eval/build_golden.py --samples 24
"""
import argparse
import json
import random

import httpx

from common import GOLDEN, load_env, render_recipe

load_env()

from recipe_rag.config import Settings  # noqa: E402
from recipe_rag.models import Recipe  # noqa: E402
from recipe_rag.store import RecipeStore  # noqa: E402

PROMPTS = {
    "dish": (
        "用户想知道某一道具体菜怎么做。写出一个用户会自然说出的问题，必须包含菜名，"
        "口吻口语化，一句话，不要出现「请根据」「以下菜谱」这类元话语。"
    ),
    "constraint": (
        "用户不知道菜名，只凭食材、口味或做法特点找菜。写出一个用户会自然说出的问题，"
        "必须【不要】出现菜名，用一到两个关键特征描述，一句话。"
    ),
}


def chat(client, settings, prompt):
    response = client.post(
        str(settings.deepseek_base_url).rstrip("/") + "/chat/completions",
        headers={"Authorization": "Bearer " + settings.deepseek_api_key.get_secret_value()},
        json={
            "model": settings.summary_model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.2,
            "max_tokens": 700,
            "response_format": {"type": "json_object"},
        },
    )
    response.raise_for_status()
    return response.json()["choices"][0]["message"]["content"].strip()


def parse(text):
    text = text.strip()
    start, end = text.find("{"), text.rfind("}")
    return json.loads(text[start : end + 1])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--samples", type=int, default=24)
    parser.add_argument("--seed", type=int, default=20260124)
    args = parser.parse_args()

    settings = Settings.from_env()
    store = RecipeStore(settings)
    rows = store.client.query(
        settings.collection, filter="", output_fields=["recipe_id", "recipe"], limit=16384
    )
    store.close()
    rows.sort(key=lambda row: row["recipe_id"])

    buckets = {}
    for row in rows:
        buckets.setdefault(row["recipe"].get("cuisine") or "", []).append(row)
    random.seed(args.seed)
    pools = {name: random.sample(bucket, len(bucket)) for name, bucket in buckets.items()}

    picked = []
    while len(picked) < args.samples and any(pools.values()):
        for name in sorted(pools):
            if pools[name] and len(picked) < args.samples:
                picked.append(pools[name].pop())
    random.shuffle(picked)

    cases = []
    with httpx.Client(timeout=120) as client:
        for index, row in enumerate(picked):
            kind = "dish" if index % 2 == 0 else "constraint"
            prompt = (
                f"{PROMPTS[kind]}\n同时给出只依据该菜谱内容的标准答案，2-3 句，"
                "覆盖菜名、关键材料与做法要点。\n"
                '只输出 JSON：{"question": "...", "reference": "..."}\n\n菜谱：\n'
                + render_recipe(row["recipe"])
            )
            payload = None
            for _ in range(4):
                try:
                    payload = parse(chat(client, settings, prompt))
                    if payload.get("question") and payload.get("reference"):
                        break
                except Exception:  # noqa: BLE001
                    payload = None
            if payload is None:
                print(f"q{index:02d} skipped")
                continue
            recipe = Recipe.model_validate(row["recipe"])
            cases.append(
                {
                    "id": index,
                    "type": kind,
                    "source_recipe_id": row["recipe_id"],
                    "source_name": recipe.name,
                    "source_cuisine": recipe.cuisine,
                    "question": payload["question"].strip(),
                    "reference": payload["reference"].strip(),
                }
            )
            print(f"q{index:02d} ok ({kind})")

    GOLDEN.write_text(json.dumps(cases, ensure_ascii=False, indent=1), encoding="utf-8")
    print("wrote", GOLDEN, "cases", len(cases))


if __name__ == "__main__":
    main()
