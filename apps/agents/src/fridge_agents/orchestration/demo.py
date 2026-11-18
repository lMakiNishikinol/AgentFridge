"""固定 meal_handler 的本地主编排验证入口。"""

import argparse
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import perf_counter, sleep
from uuid import uuid4

from fridge_bridge.business import ContextResult, ProposalCreate
from fridge_bridge.runtime import PlannerRequest

from fridge_agents.analysis.graph import build_analysis_agent
from fridge_agents.analysis.schemas import Catalog
from fridge_agents.analysis.tools import build_catalog_tools
from fridge_agents.config import Workspace
from fridge_agents.errors import AgentFailure
from fridge_agents.orchestration.checkpoints import FileCheckpointSaver
from fridge_agents.orchestration.main import MainInput, MainServices
from fridge_agents.orchestration.meal import (
    MealServices,
    RecipeSearchData,
    RetrievalPlan,
    RunScope,
    ScopedRead,
    build_meal_graph,
)
from fridge_agents.orchestration.runtime import AgentRuntime
from fridge_agents.orchestration.tools import PlanningResult, build_orchestration_tools
from fridge_agents.vision.graph import build_vision_agent


class DemoVisionProvider:
    mode = "test"

    def describe(self, image, prompt):
        raise AgentFailure("DEMO_VISION_DISABLED", "本例验证主对话，请使用①②测试验证设备入口")


def run_demo(mode: str, directory: Path) -> dict:
    now = datetime.now(UTC)
    request = PlannerRequest(
        request_id=f"req-{uuid4().hex}",
        task_id=f"task-{uuid4().hex}",
        invocation_id=f"inv-{uuid4().hex}",
        context_id="demo-context",
        execution_not_after=now + timedelta(minutes=5),
        reply_deadline_at=now + timedelta(minutes=6),
        checkpoint_id="demo-checkpoint",
        agent="main",
        route_id="0123abcd",
        thread_id=f"thread-{uuid4().hex}",
        query="给两个人安排晚饭",
    )
    context = ContextResult.model_validate(
        {
            "context_id": request.context_id,
            "versions": {"inventory_version": 3, "profile_version": 2},
            "inventory": [],
            "profile": {"explicit": None, "inferred": []},
            "candidates": [],
            "evidence": [],
            "missing_fields": [],
        }
    )
    candidates = RecipeSearchData(
        items=[
            {
                "recipe_id": "demo-recipe",
                "recipe": {"title": "番茄炒蛋"},
                "source": {"title": "固定编排样例"},
                "score": 1,
            }
        ],
        embedding_model="fixture",
        embedding_profile="fixture-v1",
    )
    timings = {}

    def read(value):
        start = perf_counter()
        sleep(0.03)
        timings["context"] = [start, perf_counter()]
        return ScopedRead(scope=value.scope, data=context)

    def search(value, query):
        start = perf_counter()
        sleep(0.03)
        timings["search"] = [start, perf_counter()]
        return ScopedRead(scope=value.scope, data=candidates)

    def meal_handler(value, current, found):
        proposal = ProposalCreate.model_validate(
            {
                "kind": "meal",
                "payload": {
                    "options": [
                        {
                            "option_id": "demo-option",
                            "mode": "new",
                            "title": found.items[0].recipe["title"],
                            "ingredients": [{"name": "番茄"}, {"name": "鸡蛋"}],
                            "steps": ["按已核对做法制作"],
                        }
                    ]
                },
                "sources": [],
                "expected_versions": current.versions.model_dump(mode="json"),
            }
        )
        return PlanningResult(proposal=proposal)

    services = MealServices(
        read_context=read,
        search=search,
        build_query=lambda value, current: f"库存版本{current.versions.inventory_version}的两人菜",
        meal_handler=meal_handler,
    )
    workspace = Workspace(Path(__file__).resolve().parents[3])
    tools = build_orchestration_tools(
        build_vision_agent(DemoVisionProvider(), workspace),
        build_analysis_agent(build_catalog_tools(Catalog(mode="fixture"))),
    )
    runtime = AgentRuntime(
        tools,
        MainServices(
            meal_graph=build_meal_graph(services).compile(),
            retrieval=lambda value: RetrievalPlan(
                mode=mode, query="两人家常菜" if mode == "parallel" else None
            ),
        ),
        checkpointer=FileCheckpointSaver(directory),
    )
    result = runtime.plan(
        MainInput(
            request=request,
            scope=RunScope(household_id="demo-house", task_id=request.task_id, input_version=1),
        )
    )
    overlap = max(timings["context"][0], timings["search"][0]) < min(
        timings["context"][1], timings["search"][1]
    )
    return {
        "mode": mode,
        "reads_overlapped": overlap,
        "response": result.model_dump(mode="json"),
        "sources": "fixed-offline-fixture",
        "enabled_tools": sorted(tools.enabled),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["parallel", "dependent"], default="parallel")
    parser.add_argument("--checkpoint-dir", type=Path, default=Path(".local/orchestration-demo"))
    args = parser.parse_args()
    print(json.dumps(run_demo(args.mode, args.checkpoint_dir), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
