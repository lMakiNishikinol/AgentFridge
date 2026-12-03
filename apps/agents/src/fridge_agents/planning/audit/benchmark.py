"""开发期合成基准：同输入比较当前规划器与指定 Git 版本，不访问外部服务。"""

import argparse
import json
import statistics
import subprocess
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from time import perf_counter

from fridge_agents.orchestration.meal import MealInput, RecipeSearchData
from fridge_agents.planning.meal import MealPlanner
from fridge_bridge.business import ContextResult, proposal_hash
from fridge_bridge.runtime import PlannerRequest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument(
        "--baseline", default="2363eb9c12d43f6268cdcb188869a34caa2abc4b"
    )
    args = parser.parse_args()
    root = args.root.resolve()
    packet = json.loads(
        (root / "apps/agents/examples/c_planning.fixture.json").read_text(
            encoding="utf-8"
        )
    )
    clock = datetime.fromisoformat(packet["clock"])
    context = ContextResult.model_validate(packet["context"])
    # 将匹配批次置于快照后方，模拟大量无关库存；两版使用完全相同的输入。
    lots = deepcopy(context.inventory)
    for lot in lots:
        lot.expires_at = None
    unrelated = [
        lots[0].model_copy(update={"lot_id": f"noise-{n}", "name": f"无关{n}"})
        for n in range(1000 - len(lots))
    ]
    context.inventory = unrelated + lots
    found = RecipeSearchData.model_validate(packet["recipes"])
    original = found.items[0]
    facts = packet["conditions"]["c_planning"]["recipe_facts"]
    original_facts = deepcopy(facts[original.recipe_id])
    found.items = []
    facts.clear()
    for n in range(50):
        candidate = deepcopy(original)
        candidate.recipe_id = f"benchmark-{n}"
        found.items.append(candidate)
        facts[candidate.recipe_id] = deepcopy(original_facts)
    value = MealInput(
        request=PlannerRequest.model_validate(packet["request"]),
        scope=packet["scope"],
        conditions=packet["conditions"],
        retrieval={"mode": "dependent"},
    )
    source = subprocess.check_output(
        [
            "git",
            "show",
            f"{args.baseline}:apps/agents/src/fridge_agents/planning/meal.py",
        ],
        cwd=root,
    ).decode("utf-8")
    namespace = {"__name__": "fridge_agents.planning._benchmark_baseline"}
    # 开发基准仅执行本仓库已审核的 Git 历史代码，不能用于不可信仓库。
    exec(compile(source, "baseline_meal.py", "exec"), namespace)  # noqa: S102
    report, hashes = {}, []
    for label, cls in [
        ("baseline", namespace["MealPlanner"]),
        ("current", MealPlanner),
    ]:
        planner = cls(clock=lambda: clock)
        planner(value, context, found)
        durations = []
        for _ in range(15):
            start = perf_counter()
            result = planner(value, context, found)
            durations.append((perf_counter() - start) * 1000)
            assert result.proposal is not None
        hashes.append(proposal_hash(result.proposal))
        report[label + "_median_ms"] = round(statistics.median(durations), 3)
    assert hashes[0] == hashes[1], "合成等价场景的提案发生变化"
    report.update(
        inventory=1000,
        candidates=50,
        repeats=15,
        equivalent_payload_hash=hashes[0],
        external_requests=0,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
