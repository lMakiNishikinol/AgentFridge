"""Does the store ever decline? Out-of-corpus queries, retrieval only.

The production API defaults `min_score` to -1, so every request returns
`top_k` hits no matter how irrelevant they are. This probe quantifies the
overlap between answerable and unanswerable cosine ranges, which is what a
relevance gate has to separate.

    uv run --locked python eval/negative_probe.py
"""
import json

from common import load_env, write_report

load_env()

from recipe_rag.config import Settings  # noqa: E402
from recipe_rag.models import SearchRequest  # noqa: E402
from recipe_rag.providers import Embeddings  # noqa: E402
from recipe_rag.store import RecipeStore  # noqa: E402

# The corpus is a Chinese home-cooking recipe set; these ask for constraints it
# was never collected for (medical diets, appliances, allergy-safe variants).
OUT_OF_CORPUS = [
    "低GI 糖尿病早餐，主食要控碳水",
    "乳糖不耐的人想吃奶油意面，有什么替代做法",
    "空气炸锅无油薯条，十分钟内能完成",
    "无麸质无蛋的早餐，给三岁小孩吃",
    "冰箱里只有冻虾仁和半颗白菜，二十分钟做一道汤",
    "孕晚期缺铁性贫血，补铁又要低盐的家常菜",
    "严格生酮晚餐，脂肪占七成以上，碳水低于 5 克",
    "术后流食，只能吃糊状、不能咀嚼的食物",
]
IN_CORPUS_CONTROL = ["西红柿炒蛋怎么做", "推荐一道清淡的蒸蛋", "有什么酸辣口味的家常菜"]


def main():
    settings = Settings.from_env()
    store = RecipeStore(settings)
    embeddings = Embeddings(settings)

    def probe(queries, label):
        rows = []
        for query in queries:
            request = SearchRequest(query=query, top_k=5)
            vector = embeddings.encode([request.query], cache=False)[0]
            data = store.search(request, vector)
            rows.append(
                {
                    "label": label,
                    "query": query,
                    "hits": len(data.items),
                    "top1": round(data.items[0].score, 4) if data.items else None,
                    "scores": [round(hit.score, 4) for hit in data.items],
                    "top1_name": data.items[0].recipe.name if data.items else None,
                }
            )
        return rows

    batch = probe(OUT_OF_CORPUS, "out_of_corpus") + probe(IN_CORPUS_CONTROL, "in_corpus")
    store.close()
    embeddings.close()

    path = write_report("negative_probe.json", batch)
    for label in ("out_of_corpus", "in_corpus"):
        subset = [row for row in batch if row["label"] == label]
        top1 = [row["top1"] for row in subset]
        flat = sorted(score for row in subset for score in row["scores"])
        print(
            f"{label}: n={len(subset)} always_top_k={all(row['hits'] == 5 for row in subset)} "
            f"top1_min={min(top1):.4f} top1_mean={sum(top1) / len(top1):.4f} "
            f"all_p50={flat[len(flat) // 2]:.4f} all_max={flat[-1]:.4f}"
        )
    print("wrote", path)


if __name__ == "__main__":
    main()
