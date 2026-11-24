"""按角色展示既有离线流程的输出；不重复实现规划和复核。"""

import argparse
import json
from pathlib import Path

from fridge_agents.planning.demo import run_fixture


def run_role(role: str, default_fixture: Path):
    if role not in {"health", "meal"}:
        raise ValueError("Only agent3 and agent4 are available")
    parser = argparse.ArgumentParser(
        description="C 的③④离线演示；不调用真实模型或业务工具"
    )
    parser.add_argument("--fixture", type=Path, default=default_fixture)
    args = parser.parse_args()
    full = run_fixture(args.fixture)
    output = {
        "agent": "agent3" if role == "health" else "agent4",
        "mode": full["mode"],
        "external_requests": full["external_requests"],
        "user_confirmed": full["user_confirmed"],
        "notice": "共用③④离线流程的分角色视图，所有模型与业务工具均为替身。",
        "result": full[role],
        "review_outcome": full["review_outcomes"].get(role),
    }
    if role == "health":
        output["current_conditions"] = full["current_conditions"]
    print(json.dumps(output, ensure_ascii=False, indent=2))
