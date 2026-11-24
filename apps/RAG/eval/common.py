"""Shared helpers for the RAG evaluation harness.

Every script in this directory is read-only against the recipe collection: it
queries, never upserts, so it is safe to run against the local Docker Milvus
that the retrieval API uses.
"""
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVAL_DIR = Path(__file__).resolve().parent
GOLDEN = EVAL_DIR / "golden_questions.json"
REPORT_DIR = ROOT / "data" / "eval"

SUMMARY_MODEL_DEFAULT = "deepseek-flash"


def load_env(path: Path | None = None) -> None:
    """Populate os.environ from apps/RAG/.env without overriding real environment."""
    path = path or (ROOT / ".env")
    if not path.exists():
        raise SystemExit(f"missing {path}; run init_env.py first")
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))


def render_recipe(recipe: dict) -> str:
    """Compact single-line view of a recipe, used as retrieved context."""
    materials = "、".join(
        f"{item['name']}{item.get('amount') or ''}" for item in recipe["materials"]
    )
    steps = " ".join(f"{index + 1}){step}" for index, step in enumerate(recipe["step"]))
    return (
        f"菜名：{recipe['name']}；菜系：{recipe.get('cuisine') or '未标注'}；"
        f"口味：{'/'.join(recipe['preference']) or '未标注'}；材料：{materials}；步骤：{steps}"
    )


def write_report(name: str, payload) -> Path:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    target = REPORT_DIR / name
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    return target


def stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
