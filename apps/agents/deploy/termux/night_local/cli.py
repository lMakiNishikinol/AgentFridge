"""Termux 夜间偏好聚合命令行入口。"""

import argparse
import json
from pathlib import Path
from typing import Sequence

from night_local.core import NightEvidenceBatch, aggregate_preferences


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="聚合智能冰箱夜间偏好证据批")
    parser.add_argument("--batch", type=Path, required=True, help="输入证据批 JSON")
    parser.add_argument("--out", type=Path, required=True, help="输出结果 JSON")
    args = parser.parse_args(argv)

    batch = NightEvidenceBatch.model_validate_json(args.batch.read_text(encoding="utf-8"))
    aggregation = aggregate_preferences(batch)
    result = {
        "effective_days": aggregation.effective_days,
        "maturity_factor": str(aggregation.maturity_factor),
        "candidates": [item.model_dump(mode="json") for item in aggregation.candidates],
    }
    args.out.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
