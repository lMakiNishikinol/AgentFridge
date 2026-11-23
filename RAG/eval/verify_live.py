"""End-to-end acceptance for the landed retrieval changes, no LLM judge.

Runs the golden set through the *live* retrieval path (configured collection,
recall depth, reranker, gate) and reports retrieval quality plus how often the
gate would refuse an answerable question. Cheaper and more direct than the RAGas
run, so it is the one to run on every retrieval change.

    .venv-eval/Scripts/python.exe eval/verify_live.py
"""
import json

from common import GOLDEN, load_env, write_report

load_env()

from negative_probe import OUT_OF_CORPUS  # noqa: E402
from recipe_rag.config import Settings  # noqa: E402
from recipe_rag.models import SearchRequest  # noqa: E402
from recipe_rag.service import RetrievalService  # noqa: E402


def main():
    settings = Settings.from_env()
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    service = RetrievalService(settings)
    print(f"collection={settings.collection} profile={settings.embedding_profile[:12]} "
          f"recall_k={settings.recall_k} min_relevance={settings.min_relevance}")

    rows = []
    try:
        for case in golden:
            # gate off: measure ranking quality on its own
            data = service.search(SearchRequest(query=case["question"], top_k=5, min_relevance=0.0))
            ids = [item.recipe_id for item in data.items]
            rank = ids.index(case["source_recipe_id"]) + 1 if case["source_recipe_id"] in ids else None
            gated = service.search(SearchRequest(query=case["question"], top_k=5))
            rows.append({"id": case["id"], "type": case["type"], "rank": rank,
                         "top_score": data.retrieval.top_score,
                         "recalled": data.retrieval.recalled,
                         "reranked": data.retrieval.reranked,
                         "gated_out": gated.retrieval.rejected,
                         "question": case["question"]})
        negatives = []
        for query in OUT_OF_CORPUS:
            data = service.search(SearchRequest(query=query, top_k=5))
            negatives.append({"query": query, "items": len(data.items),
                              "top_score": data.retrieval.top_score,
                              "rejected": data.retrieval.rejected})
    finally:
        service.close()

    hit1 = sum(1 for row in rows if row["rank"] == 1)
    hit5 = sum(1 for row in rows if row["rank"] and row["rank"] <= 5)
    mrr = sum(1.0 / row["rank"] for row in rows if row["rank"]) / len(rows)
    gated = sum(1 for row in rows if row["gated_out"])
    degraded = sum(1 for row in rows if not row["reranked"])
    refused = sum(1 for row in negatives if row["rejected"])
    print(f"hit@1={hit1}/{len(rows)} hit@5={hit5}/{len(rows)} mrr={mrr:.4f}")
    print(f"answerable refused by gate: {gated}/{len(rows)} (lower is better)")
    print(f"out-of-corpus refused by gate: {refused}/{len(negatives)} (higher is better)")
    print(f"rerank degraded: {degraded}/{len(rows)}")
    print("answerable top_score:", sorted(round(row["top_score"], 4) for row in rows if row["top_score"] is not None))
    print("out-of-corpus top_score:", sorted(round(row["top_score"], 4) for row in negatives if row["top_score"] is not None))
    path = write_report("verify_live.json", {"collection": settings.collection,
                                             "profile": settings.embedding_profile,
                                             "threshold": settings.min_relevance,
                                             "rows": rows, "negatives": negatives})
    print("wrote", path)


if __name__ == "__main__":
    main()
