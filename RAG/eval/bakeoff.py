"""Bake-off: which text should we vectorize, and does a reranker help?

Stage 1 `questions`: generate 3 realistic user utterances per recipe (LLM).
Stage 2 `embed`    : embed every candidate text variant (Bailian, same profile).
Stage 3 `eval`     : rank all 605 recipes for the 24 golden questions plus 8
                     out-of-corpus queries, per variant, then rerank the top-20
                     of the winners with gte-rerank-v2.

Only the embedding text varies between variants; the model, queries and corpus
are identical, so every delta is attributable to the text format. This is the
P0-3 decision: what should go into the vector.
"""
import argparse
import asyncio
import json
import os
import pathlib
import sys

import httpx
import numpy as np

from common import GOLDEN, REPORT_DIR, ROOT as RAG_ROOT

WORK = REPORT_DIR
NPZ = WORK / "variant_vectors.npz"
TASTE_ZH = {
    "sweet": "甜", "sour": "酸", "salty": "咸", "bitter": "苦", "umami": "鲜",
    "spicy": "辣", "numbing": "麻", "garlicky": "蒜香", "smoky": "烟熏", "mild": "清淡",
}
NEGATIVES = [
    "低GI 糖尿病早餐，主食要控碳水",
    "乳糖不耐的人想吃奶油意面，有什么替代做法",
    "空气炸锅无油薯条，十分钟内能完成",
    "无麸质无蛋的早餐，给三岁小孩吃",
    "冰箱里只有冻虾仁和半颗白菜，二十分钟做一道汤",
    "孕晚期缺铁性贫血，补铁又要低盐的家常菜",
    "严格生酮晚餐，脂肪占七成以上，碳水低于 5 克",
    "术后流食，只能吃糊状、不能咀嚼的食物",
]


def load_env():
    for line in (RAG_ROOT / ".env").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    if str(RAG_ROOT) not in sys.path:
        sys.path.insert(0, str(RAG_ROOT))


load_env()

from recipe_rag.config import Settings  # noqa: E402
from recipe_rag.models import Recipe  # noqa: E402
from recipe_rag.store import RecipeStore  # noqa: E402

SETTINGS = Settings.from_env()


def load_recipes():
    cache = WORK / "corpus_recipes.json"
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    store = RecipeStore(SETTINGS)
    rows = store.client.query(
        SETTINGS.collection, filter="", output_fields=["recipe_id", "recipe"], limit=16384
    )
    store.close()
    rows.sort(key=lambda row: row["recipe_id"])
    cache.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    return rows


# ---------------------------------------------------------------- candidates
def text_json(recipe):
    """The format that was live before af_recipes_v2: the whole recipe as JSON."""
    return json.dumps(Recipe.model_validate(recipe).model_dump(mode="json"),
                      ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def card(recipe, material_limit=8, step_chars=0):
    """Human-readable one-liner instead of a serialized object.

    The default arguments reproduce production exactly, so this variant cannot
    drift away from `Recipe.search_card()`.
    """
    model = Recipe.model_validate(recipe)
    if material_limit == 8 and not step_chars:
        return model.search_card()
    materials = [item["name"] for item in recipe["materials"]]
    if material_limit:
        materials = materials[:material_limit]
    parts = [
        f"菜名：{recipe['name']}",
        f"菜系：{recipe.get('cuisine') or '家常'}",
        f"口味：{'/'.join(TASTE_ZH[t] for t in recipe['preference']) or '未标注'}",
        f"主料：{'、'.join(materials)}",
    ]
    if step_chars:
        parts.append("做法要点：" + "；".join(s[:step_chars] for s in recipe["step"][:2]))
    return "；".join(parts)


def variant_text_map(recipes, questions):
    return {
        "json": [text_json(row["recipe"]) for row in recipes],
        "card": [card(row["recipe"]) for row in recipes],
        "card_step": [card(row["recipe"], material_limit=0, step_chars=40) for row in recipes],
        "material_only": [card(row["recipe"], material_limit=0) for row in recipes],
        "qa": ["\n".join(group) for group in questions],
        "qa_flat": [question for group in questions for question in group],
    }


# ---------------------------------------------------------------- stage 1
GEN_PROMPT = """下面是若干道菜谱。请为每道菜各写 3 个中文用户问句，模拟真实用户在智能冰箱里找菜的口吻：
1) 报菜名问做法（必须含菜名）；
2) 只凭食材/口味特征找菜（【不要】出现菜名）；
3) 问做法关键点或成品口感（【不要】出现菜名）。
每句不超过 25 字，不要出现"菜谱""根据""下面"等元话语。
只输出 JSON 对象，形如 {"items": [{"id": "<序号>", "questions": ["...", "...", "..."]}, ...]}。
"""


async def stage_questions(workers=5, batch=5):
    target = WORK / "recipe_questions.json"
    if target.exists():
        print("questions cache hit", flush=True)
        return
    recipes = load_recipes()
    chunks = [recipes[i : i + batch] for i in range(0, len(recipes), batch)]
    results = {}
    gate = asyncio.Semaphore(workers)

    async with httpx.AsyncClient(timeout=240) as client:

        async def run(chunk):
            lines = []
            for row in chunk:
                recipe = row["recipe"]
                materials = "、".join(m["name"] for m in recipe["materials"][:10])
                lines.append(
                    f"序号 {row['recipe_id'][:8]}｜菜名 {recipe['name']}｜"
                    f"菜系 {recipe.get('cuisine') or '家常'}｜"
                    f"口味 {'/'.join(TASTE_ZH[t] for t in recipe['preference']) or '未标注'}｜"
                    f"主料 {materials}"
                )
            async with gate:
                for attempt in range(3):
                    try:
                        response = await client.post(
                            str(SETTINGS.deepseek_base_url).rstrip("/") + "/chat/completions",
                            headers={"Authorization": "Bearer " + SETTINGS.deepseek_api_key.get_secret_value()},
                            json={
                                "model": SETTINGS.summary_model,
                                "messages": [{"role": "user", "content": GEN_PROMPT + "\n".join(lines)}],
                                "temperature": 0.4,
                                "max_tokens": 2000,
                                "response_format": {"type": "json_object"},
                            },
                        )
                        response.raise_for_status()
                        text = response.json()["choices"][0]["message"]["content"]
                        start, end = text.find("{"), text.rfind("}")
                        payload = json.loads(text[start : end + 1])
                        items = payload.get("items") or next(
                            value for value in payload.values() if isinstance(value, list)
                        )
                        for item in items:
                            results[str(item["id"])[:8]] = [q.strip() for q in item["questions"]][:3]
                        return
                    except Exception as exc:  # noqa: BLE001
                        if attempt == 2:
                            print("batch failed", chunk[0]["recipe_id"][:8], type(exc).__name__, flush=True)
                        await asyncio.sleep(1.5)

        await asyncio.gather(*(run(chunk) for chunk in chunks))

    questions = []
    for row in recipes:
        group = results.get(row["recipe_id"][:8]) or [f"{row['recipe']['name']}怎么做"]
        questions.append(group)
    target.write_text(json.dumps(questions, ensure_ascii=False), encoding="utf-8")
    filled = sum(1 for group in questions if len(group) > 1)
    print(f"questions: {filled}/{len(questions)} recipes with >=2 questions", flush=True)


# ---------------------------------------------------------------- stage 2
def embed_batch(texts, client):
    vectors = []
    for offset in range(0, len(texts), 10):
        batch = texts[offset : offset + 10]
        response = client.post(
            str(SETTINGS.bailian_base_url).rstrip("/") + "/embeddings",
            headers={"Authorization": "Bearer " + SETTINGS.bailian_api_key.get_secret_value()},
            json={
                "model": SETTINGS.embedding_model,
                "input": batch,
                "dimensions": SETTINGS.embedding_dim,
                "encoding_format": "float",
            },
        )
        response.raise_for_status()
        rows = sorted(response.json()["data"], key=lambda row: row["index"])
        vectors.extend(row["embedding"] for row in rows)
        if offset % 200 == 0:
            print(f"  embedded {offset}/{len(texts)}", flush=True)
    return np.asarray(vectors, dtype=np.float32)


def stage_embed():
    recipes = load_recipes()
    questions = json.loads((WORK / "recipe_questions.json").read_text(encoding="utf-8"))
    texts = variant_text_map(recipes, questions)
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))

    payload = {}
    if NPZ.exists():
        with np.load(NPZ) as saved:
            payload = {key: saved[key] for key in saved.files}
        print("resuming, have", sorted(payload), flush=True)

    wanted = {tag: texts[tag] for tag in ("json", "card", "card_step", "material_only", "qa", "qa_flat")}
    wanted["golden"] = [case["question"] for case in golden]
    wanted["negative"] = NEGATIVES

    with httpx.Client(timeout=240) as client:
        for tag, batch_texts in wanted.items():
            if tag in payload and len(payload[tag]) == len(batch_texts):
                continue
            print(f"embedding {tag} ({len(batch_texts)} texts)", flush=True)
            payload[tag] = embed_batch(batch_texts, client)

    np.savez_compressed(NPZ, **payload)
    print("wrote", NPZ, f"{NPZ.stat().st_size / 1e6:.1f} MB", sorted(payload), flush=True)


# ---------------------------------------------------------------- stage 3
def normalize(matrix):
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return matrix / norms


def stage_eval(rerank=True, top_n=20):
    recipes = load_recipes()
    questions = json.loads((WORK / "recipe_questions.json").read_text(encoding="utf-8"))
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    data = np.load(NPZ)
    ids = [row["recipe_id"] for row in recipes]
    texts = variant_text_map(recipes, questions)

    docs = {tag: normalize(data[tag]) for tag in ("json", "card", "card_step", "material_only")}
    qa_concat = normalize(data["qa"])
    qa_flat = normalize(data["qa_flat"])
    gold_vecs = normalize(data["golden"])
    neg_vecs = normalize(data["negative"])
    targets = np.array([ids.index(case["source_recipe_id"]) for case in golden])

    offsets = np.cumsum([0] + [len(group) for group in questions])

    def qa_group_scores(query_matrix):
        """Max-pool the 3 question vectors of each recipe against the queries."""
        scores = np.zeros((len(query_matrix), len(recipes)), dtype=np.float32)
        for position in range(len(recipes)):
            block = qa_flat[offsets[position] : offsets[position + 1]]
            scores[:, position] = (query_matrix @ block.T).max(axis=1)
        return scores

    single = {tag: gold_vecs @ matrix.T for tag, matrix in docs.items()}
    qa_scores = qa_group_scores(gold_vecs)
    qa_cat_scores = gold_vecs @ qa_concat.T
    hybrid_card = np.maximum(single["card"], qa_scores)
    hybrid_material = np.maximum(single["material_only"], qa_scores)

    candidates = {
        "json (live today)": single["json"],
        "card (human sentence)": single["card"],
        "card_step (sentence + steps)": single["card_step"],
        "material_only (no step text)": single["material_only"],
        "qa_concat (3 questions, 1 vector)": qa_cat_scores,
        "qa (3 questions, max-pool)": qa_scores,
        "hybrid card+qa": hybrid_card,
        "hybrid material+qa": hybrid_material,
    }

    neg_single = {tag: neg_vecs @ matrix.T for tag, matrix in docs.items()}
    neg_qa = qa_group_scores(neg_vecs)
    neg_cat = neg_vecs @ qa_concat.T
    negatives = {
        "json (live today)": neg_single["json"],
        "card (human sentence)": neg_single["card"],
        "card_step (sentence + steps)": neg_single["card_step"],
        "material_only (no step text)": neg_single["material_only"],
        "qa_concat (3 questions, 1 vector)": neg_cat,
        "qa (3 questions, max-pool)": neg_qa,
        "hybrid card+qa": np.maximum(neg_single["card"], neg_qa),
        "hybrid material+qa": np.maximum(neg_single["material_only"], neg_qa),
    }

    def metrics(matrix):
        rows = np.arange(len(golden))[:, None]
        order = np.argsort(-matrix, axis=1)
        rank = np.array([int(np.where(order[i] == targets[i])[0][0]) for i in range(len(golden))])
        return int((rank == 0).sum()), int((rank < 5).sum()), float((1.0 / (rank + 1)).mean()), rank

    results = []
    print(f"{'variant':32s} {'hit@1':>6s} {'hit@5':>6s} {'MRR':>7s} {'pos_top1':>9s} {'neg_top1':>9s} {'gap':>7s}")
    for name, matrix in candidates.items():
        hit1, hit5, mrr, _ = metrics(matrix)
        pos_top1 = float(matrix.max(axis=1).mean())
        neg_top1 = float(negatives[name].max(axis=1).mean())
        print(f"{name:32s} {hit1:6d} {hit5:6d} {mrr:7.4f} {pos_top1:9.4f} {neg_top1:9.4f} {pos_top1 - neg_top1:+7.4f}")
        results.append({"variant": name, "hit1": hit1, "hit5": hit5, "mrr": round(mrr, 4),
                        "pos_top1": round(pos_top1, 4), "neg_top1": round(neg_top1, 4),
                        "gap": round(pos_top1 - neg_top1, 4)})

    if not rerank:
        (WORK / "bakeoff_results.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
        return results

    def rerank_scores(query, documents):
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
        return [row["relevance_score"] for row in response.json()["output"]["results"]]

    for label, matrix, doc_texts in (
        ("card + gte-rerank-v2(top20)", single["card"], [[text] for text in texts["card"]]),
        ("hybrid card+qa + gte-rerank-v2(top20)", hybrid_card,
         [[texts["card"][i], *questions[i]] for i in range(len(ids))]),
    ):
        ranks = []
        for index, case in enumerate(golden):
            top = np.argsort(-matrix[index])[:top_n]
            documents = []
            for position in top:
                group = doc_texts[position]
                if len(group) == 1:
                    documents.append(group[0])
                    continue
                card_sim = float(docs["card"][position] @ gold_vecs[index])
                block = qa_flat[offsets[position] : offsets[position + 1]]
                question_sims = block @ gold_vecs[index]
                best_question = int(np.argmax(question_sims))
                documents.append(group[0] if card_sim >= float(question_sims[best_question]) else group[1 + best_question])
            scores = rerank_scores(case["question"], documents)
            order = [int(top[i]) for i in np.argsort(-np.asarray(scores))]
            rank = order.index(int(targets[index])) if int(targets[index]) in order else len(order)
            ranks.append(rank)
        ranks = np.asarray(ranks)
        hit1 = int((ranks == 0).sum())
        hit5 = int((ranks < 5).sum())
        mrr = float((1.0 / (ranks + 1)).mean())
        print(f"{label:32s} {hit1:6d} {hit5:6d} {mrr:7.4f}")
        results.append({"variant": label, "hit1": hit1, "hit5": hit5, "mrr": round(mrr, 4)})

    (WORK / "bakeoff_results.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", choices=["questions", "embed", "eval", "all"])
    parser.add_argument("--no-rerank", action="store_true")
    args = parser.parse_args()
    if args.stage in ("questions", "all"):
        asyncio.run(stage_questions())
    if args.stage in ("embed", "all"):
        stage_embed()
    if args.stage in ("eval", "all"):
        stage_eval(rerank=not args.no_rerank)
