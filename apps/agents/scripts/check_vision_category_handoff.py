"""用合成样例离线联验①的识别分类和设备子图的②调用边界。"""

import argparse
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import sys

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[3]
EXAMPLES = ROOT / "apps/agents/examples"
FIXTURES = EXAMPLES / "vision_category_handoff/cases.json"
sys.path[:0] = [str(ROOT / "apps/agents/src"), str(ROOT / "packages/bridge-contracts/src"),
                str(ROOT / "packages/nutrition-core/src")]
os.environ.update(LANGSMITH_TRACING="false", LANGCHAIN_TRACING_V2="false")

from langchain_core.runnables import RunnableLambda

from fridge_agents.analysis.schemas import AnalysisResult
from fridge_agents.config import Workspace
from fridge_agents.orchestration.graph import build_device_graph
from fridge_agents.orchestration.tools import build_orchestration_tools
from fridge_agents.vision.graph import build_vision_agent
from fridge_agents.vision.providers import ProviderReply


class FixedProvider:
    mode = "test"

    def __init__(self, case):
        self.case = case

    def describe(self, _image, _prompt):
        content = json.dumps({"foods": self.case["fixed_foods"]}, ensure_ascii=False)
        return ProviderReply(content, "category-handoff-fixture", f"fixture-{self.case['id']}",
                             datetime(2026, 1, 1, tzinfo=UTC))


def run_case(case, workspace):
    case_id = case["id"]
    analysis_requests = []

    def analyze_fixture(state):
        request = state["input"]
        analysis_requests.append(request.model_dump(mode="json"))
        # 只验证②的调用与入参，固定结果不包含营养或保存判断。
        return {"result": AnalysisResult(mode="fixture", status="needs_input",
                                         request_id=request.request_id, food_name=request.food_name,
                                         missing_fields=["weight_g"])}

    vision = {
        "request": {
            "request_id": f"demo-request-{case_id}", "task_id": f"demo-task-{case_id}",
            "event_id": f"demo-event-{case_id}", "observed_event_version": 0,
            "inference_run_id": f"demo-run-{case_id}",
            "images": [{"frame_id": f"demo-frame-{case_id}", "media_ref": "demo-image",
                        "sha256": case["image_sha256"]}],
        },
        "local_images": {"demo-image": case["image"]},
    }
    # 样例标注只进入报告，运行时只收到图、请求关联与固定 Provider 响应。
    agent = build_vision_agent(FixedProvider(case), workspace)
    tools = build_orchestration_tools(agent, RunnableLambda(analyze_fixture))
    state = build_device_graph(tools).compile().invoke({"input": {"vision": vision}})
    observation = state["vision_result"]
    r01 = observation.response
    outcome = state["outcome"]
    actual = {
        "r01_state": r01.state if r01 else None,
        "r01_names": [item.name for item in r01.items] if r01 else [],
        "device_state": outcome.state,
        "device_missing_fields": outcome.missing_fields,
        "analysis_food_names": [item["food_name"] for item in analysis_requests],
    }
    return {
        **case, "vision_input": vision, "vision_result": observation.model_dump(mode="json"),
        "device_outcome": outcome.model_dump(mode="json"), "analysis_requests": analysis_requests,
        "actual": actual, "passed": actual == case["expected"],
    }


def main():
    cases = json.loads(FIXTURES.read_text(encoding="utf-8"))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="新建 JSON 报告，省略时输出到 stdout")
    args = parser.parse_args()
    workspace = Workspace(EXAMPLES)
    results = [run_case(case, workspace) for case in cases]
    report = {"response_source": "fixed_fixture", "real_model_called": False,
              "analysis_provider": "fixture", "confirmation_path_executed": False, "cases": results}
    payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output is None:
        sys.stdout.write(payload)
    else:
        with args.output.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(payload)
    return int(not all(case["passed"] for case in results))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
