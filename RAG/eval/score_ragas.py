"""End-to-end RAG quality score with RAGas.

Measures the live system, not a fixture: it embeds each golden question through
the same Bailian profile, searches the live collection through `RecipeStore`,
renders the hits the way the agent adapter would, generates an answer with the
same DeepSeek model, and only then scores that trace.

    uv run --locked python eval/score_ragas.py --limit 24

Writes data/eval/scores_<utc>.json (scores only; golden questions live in
eval/golden_questions.json).
"""
import argparse
import asyncio
import json
import os
import warnings

import httpx

warnings.filterwarnings("ignore")

from common import GOLDEN, load_env, render_recipe, stamp, write_report

load_env()

from openai import AsyncOpenAI, OpenAI  # noqa: E402
from ragas.embeddings import embedding_factory  # noqa: E402
from ragas.llms import llm_factory  # noqa: E402
from ragas.metrics.collections import (  # noqa: E402
    AnswerCorrectness,
    AnswerRelevancy,
    ContextPrecision,
    ContextRecall,
    Faithfulness,
    SemanticSimilarity,
)

from recipe_rag.config import Settings  # noqa: E402
from recipe_rag.models import SearchRequest  # noqa: E402
from recipe_rag.providers import Embeddings  # noqa: E402
from recipe_rag.store import RecipeStore  # noqa: E402

ANSWER_SYSTEM = (
    "你是智能冰箱的菜谱助手。只能依据给出的检索结果回答；检索结果不足以回答时，"
    "直接说「现有菜谱里没有找到合适的」，不要编造。回答控制在 120 字以内。"
)
METRICS = [
    "faithfulness",
    "answer_relevancy",
    "context_precision",
    "context_recall",
    "answer_correctness",
    "semantic_similarity",
]


def generate_answer(settings, question, contexts):
    joined = "\n\n".join(f"[{index + 1}] {text}" for index, text in enumerate(contexts))
    with httpx.Client(timeout=120) as client:
        response = client.post(
            str(settings.deepseek_base_url).rstrip("/") + "/chat/completions",
            headers={"Authorization": "Bearer " + settings.deepseek_api_key.get_secret_value()},
            json={
                "model": settings.summary_model,
                "messages": [
                    {"role": "system", "content": ANSWER_SYSTEM},
                    {"role": "user", "content": f"检索结果：\n{joined}\n\n用户问题：{question}"},
                ],
                "temperature": 0.2,
                "max_tokens": 500,
            },
        )
        response.raise_for_status()
        return response.json()["choices"][0]["message"]["content"].strip()


def retrieve(settings, store, embeddings, case, top_k):
    request = SearchRequest(query=case["question"], top_k=top_k)
    vector = embeddings.encode([request.query], cache=False)[0]
    data = store.search(request, vector)
    ids = [hit.recipe_id for hit in data.items]
    rank = ids.index(case["source_recipe_id"]) + 1 if case["source_recipe_id"] in ids else None
    return {
        "contexts": [render_recipe(hit.recipe.model_dump(mode="json")) for hit in data.items],
        "scores": [round(hit.score, 6) for hit in data.items],
        "hit_names": [hit.recipe.name for hit in data.items],
        "source_rank": rank,
    }


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=0, help="score the first N golden cases")
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--workers", type=int, default=6)
    args = parser.parse_args()

    cases = json.loads(GOLDEN.read_text(encoding="utf-8"))
    if args.limit:
        cases = cases[: args.limit]
    print("cases", len(cases))

    settings = Settings.from_env()
    store = RecipeStore(settings)
    embeddings_api = Embeddings(settings)
    for case in cases:
        case.update(retrieve(settings, store, embeddings_api, case, args.top_k))
        case["answer"] = generate_answer(settings, case["question"], case["contexts"])
        print(f"q{case['id']:02d} hits={len(case['contexts'])} rank={case['source_rank']}", flush=True)
    store.close()
    embeddings_api.close()

    judge = OpenAI(
        api_key=settings.deepseek_api_key.get_secret_value(),
        base_url=str(settings.deepseek_base_url),
        timeout=300,
    )
    async_embedder = AsyncOpenAI(
        api_key=settings.bailian_api_key.get_secret_value(),
        base_url=str(settings.bailian_base_url),
        timeout=300,
    )
    llm = llm_factory(settings.summary_model, client=judge, max_tokens=16384)
    judge_embeddings = embedding_factory(
        provider="openai", model=settings.embedding_model, client=async_embedder
    )

    faithfulness = Faithfulness(llm=llm)
    relevancy = AnswerRelevancy(llm=llm, embeddings=judge_embeddings)
    precision = ContextPrecision(llm=llm)
    recall = ContextRecall(llm=llm)
    correctness = AnswerCorrectness(llm=llm, embeddings=judge_embeddings)
    similarity = SemanticSimilarity(embeddings=judge_embeddings)
    gate = asyncio.Semaphore(args.workers)

    async def guarded(name, coro):
        async with gate:
            try:
                return name, float((await coro).value), None
            except Exception as exc:  # noqa: BLE001
                return name, None, f"{type(exc).__name__}: {str(exc)[:160]}"

    async def score(case):
        question, answer, reference = case["question"], case["answer"], case["reference"]
        contexts = case["contexts"]
        results = await asyncio.gather(
            guarded("faithfulness", faithfulness.ascore(
                user_input=question, response=answer, retrieved_contexts=contexts)),
            guarded("answer_relevancy", relevancy.ascore(
                user_input=question, response=answer)),
            guarded("context_precision", precision.ascore(
                user_input=question, reference=reference, retrieved_contexts=contexts)),
            guarded("context_recall", recall.ascore(
                user_input=question, retrieved_contexts=contexts, reference=reference)),
            guarded("answer_correctness", correctness.ascore(
                user_input=question, response=answer, reference=reference)),
            guarded("semantic_similarity", similarity.ascore(
                response=answer, reference=reference)),
        )
        row = {key: case[key] for key in
               ("id", "type", "question", "reference", "answer", "source_name", "source_rank", "scores")}
        errors = {}
        for name, value, error in results:
            row[name] = value
            if error:
                errors[name] = error
        row["errors"] = errors
        print(f"q{case['id']:02d} scored", flush=True)
        return row

    rows = sorted(await asyncio.gather(*(score(case) for case in cases)), key=lambda row: row["id"])

    def block(subset, label):
        print(f"--- {label} ---")
        for name in METRICS:
            values = [row[name] for row in subset if row.get(name) is not None]
            if not values:
                print(f"  {name:20s} n=0")
                continue
            mean = sum(values) / len(values)
            spread = sum((value - mean) ** 2 for value in values)
            sd = (spread / (len(values) - 1)) ** 0.5 if len(values) > 1 else 0.0
            ci = 1.96 * sd / len(values) ** 0.5
            low = sum(1 for value in values if value < 0.5)
            print(f"  {name:20s} mean={mean:.3f} sd={sd:.3f} ci95=±{ci:.3f} "
                  f"n={len(values)}/{len(subset)} below_0.5={low}")

    ranks = [case["source_rank"] for case in cases]
    hits = sum(1 for rank in ranks if rank)
    mrr = sum(1.0 / rank for rank in ranks if rank) / len(ranks)
    top1 = sum(case["scores"][0] for case in cases if case["scores"]) / len(cases)
    print(f"--- retrieval --- hit@{args.top_k}={hits}/{len(cases)} mrr={mrr:.3f} top1_cos={top1:.3f}")

    block(rows, "all")
    for kind in sorted({row["type"] for row in rows}):
        block([row for row in rows if row["type"] == kind], kind)

    payload = {
        "generated_at": stamp(),
        "top_k": args.top_k,
        "summary_model": settings.summary_model,
        "embedding_model": settings.embedding_model,
        "embedding_profile": settings.embedding_profile,
        "retrieval": {"hit_at_k": hits, "n": len(cases), "mrr": round(mrr, 4), "top1_cos": round(top1, 4)},
        "rows": rows,
    }
    path = write_report(f"scores_{payload['generated_at']}.json", payload)
    print("wrote", path)


if __name__ == "__main__":
    asyncio.run(main())
