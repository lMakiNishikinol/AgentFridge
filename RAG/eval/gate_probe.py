"""Two follow-ups on the bake-off winner:

1. Per-case ranks: where does `card` beat the live `json` format?
2. Gate probe: can the *reranker* score separate answerable from
   out-of-corpus questions, where raw cosine could not?

Output feeds the improvement plan: (1) proves the embedding-text fix, (2) decides
whether the relevance gate belongs on the rerank score instead of cosine.
"""
import json
import pathlib

import httpx
import numpy as np

from common import REPORT_DIR

WORK = REPORT_DIR

import bakeoff  # noqa: E402  (reuses env loading, loaders, variant texts)

SETTINGS = bakeoff.SETTINGS
GOLDEN = bakeoff.GOLDEN


def rerank(query, documents):
    response = httpx.post(
        "https://dashscope.aliyuncs.com/api/v1/services/rerank/text-rerank/text-rerank",
        headers={"Authorization": "Bearer " + SETTINGS.bailian_api_key.get_secret_value(),
                 "Content-Type": "application/json"},
        json={
            "model": "gte-rerank-v2",
            "input": {"query": query, "documents": documents},
            "parameters": {"return_documents": False, "top_n": len(documents)},
        },
        timeout=90,
    )
    response.raise_for_status()
    rows = response.json()["output"]["results"]
    return [row["relevance_score"] for row in rows]


def main():
    recipes = bakeoff.load_recipes()
    questions = json.loads((WORK / "recipe_questions.json").read_text(encoding="utf-8"))
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    data = np.load(bakeoff.NPZ)
    ids = [row["recipe_id"] for row in recipes]
    targets = [ids.index(case["source_recipe_id"]) for case in golden]

    def norm(matrix):
        return bakeoff.normalize(matrix)

    gold_vecs = norm(data["golden"])
    neg_vecs = norm(data["negative"])
    docs = {tag: norm(data[tag]) for tag in ("json", "card")}
    texts = bakeoff.variant_text_map(recipes, questions)

    # ---- 1. per-case ranks ----
    print("case  type        json_rank  card_rank   q15-like regressions marked")
    rows = []
    for name, matrix in (("json", gold_vecs @ docs["json"].T), ("card", gold_vecs @ docs["card"].T)):
        order = np.argsort(-matrix, axis=1)
        ranks = []
        for i in range(len(golden)):
            position = list(order[i]).index(targets[i])
            ranks.append(position + 1)
        rows.append(ranks)
    improved = []
    for index, case in enumerate(golden):
        before, after = rows[0][index], rows[1][index]
        flag = "" if after <= before else " <-- WORSE"
        if after != before:
            improved.append({"id": case["id"], "type": case["type"], "json": before, "card": after})
        print(f"q{case['id']:02d}  {case['type']:11s} {before:8d} {after:10d}{flag}")
    print("changed ranks:", json.dumps(improved, ensure_ascii=False))

    # ---- 2. gate probe on rerank score ----
    print("\n--- gate probe: cosine top-20 candidates reranked ---")
    def top1_rerank(query, query_vec, matrix, tag):
        top = np.argsort(-(matrix @ query_vec))[:20]
        scores = rerank(query, [texts[tag][int(position)] for position in top])
        best = int(top[int(np.argmax(scores))])
        return max(scores), best

    positive, negative = [], []
    for case, vector in zip(golden, gold_vecs):
        score, best = top1_rerank(case["question"], vector, docs["card"], "card")
        positive.append((score, best == targets[case["id"]], case["question"]))
    for query, vector in zip(bakeoff.NEGATIVES, neg_vecs):
        score, best = top1_rerank(query, vector, docs["card"], "card")
        negative.append((score, recipes[best]["recipe"]["name"], query))

    print("answerable (rerank top1 score):")
    for score, correct, question in sorted(positive):
        print(f"  {score:.4f}  correct={correct}  {question}")
    print("out-of-corpus (rerank top1 score):")
    for score, name, query in sorted(negative):
        print(f"  {score:.4f}  best={name}  {query}")

    pos_scores = np.array([score for score, _, _ in positive])
    neg_scores = np.array([score for score, _, _ in negative])
    print(f"pos: min={pos_scores.min():.4f} p25={np.percentile(pos_scores, 25):.4f} "
          f"median={np.median(pos_scores):.4f} max={pos_scores.max():.4f}")
    print(f"neg: min={neg_scores.min():.4f} median={np.median(neg_scores):.4f} max={neg_scores.max():.4f}")
    print("\n threshold  kept_pos  rejected_neg")
    for threshold in (0.30, 0.35, 0.40, 0.45, 0.50, 0.55, 0.60, 0.65, 0.70):
        kept = int((pos_scores >= threshold).sum())
        rejected = int((neg_scores < threshold).sum())
        print(f"  {threshold:.2f}      {kept:2d}/{len(pos_scores)}      {rejected:2d}/{len(neg_scores)}")

    payload = {
        "per_case_ranks": {"json": rows[0], "card": rows[1], "changed": improved},
        "gate": {
            "positive": [{"score": round(score, 4), "correct": correct, "question": question}
                         for score, correct, question in positive],
            "negative": [{"score": round(score, 4), "best": name, "question": query}
                         for score, name, query in negative],
        },
    }
    (WORK / "gate_probe.json").write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
