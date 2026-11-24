"""按角色展示既有离线流程的输出；不重复实现规划和复核。"""

import argparse
import json
from pathlib import Path

from fridge_agents.planning.demo import run_fixture

ROLES = ("health", "meal")


def build_role_output(role: str, fixture: Path) -> dict:
    """返回单个角色的离线视图；不新增模型调用、工具或写库行为。"""
    if role not in ROLES:
        raise ValueError(f"role must be one of {ROLES}")
    full = run_fixture(fixture)
    output = {
        "role": role,
        "mode": full["mode"],
        "external_requests": full["external_requests"],
        "user_confirmed": full["user_confirmed"],
        "notice": "共用③④离线流程的分角色视图，所有模型与业务工具均为替身。",
        "result": full[role],
        "review_outcome": full["review_outcomes"].get(role),
    }
    if role == "health":
        output["current_conditions"] = full["current_conditions"]
    return output


def run_role(role: str, default_fixture: Path, argv: list[str] | None = None):
    parser = argparse.ArgumentParser(
        description="C 的③④离线演示；不调用真实模型或业务工具"
    )
    parser.add_argument("--fixture", type=Path, default=default_fixture)
    args = parser.parse_args(argv)
    print(json.dumps(build_role_output(role, args.fixture), ensure_ascii=False, indent=2))
