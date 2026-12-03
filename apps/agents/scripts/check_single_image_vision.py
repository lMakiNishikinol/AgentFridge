"""通过①的正式单图入口复跑四个离线联验样例。"""

import argparse
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import sys

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[3]
EXAMPLES = ROOT / "apps/agents/examples"
SAMPLES = EXAMPLES / "single_image_vision/cases.json"
sys.path[:0] = [str(ROOT / "apps/agents/src"), str(ROOT / "packages/bridge-contracts/src")]
os.environ.update(LANGSMITH_TRACING="false", LANGCHAIN_TRACING_V2="false")

from fridge_agents.config import Workspace
from fridge_agents.errors import AgentFailure
from fridge_agents.vision.graph import build_vision_agent
from fridge_agents.vision.providers import ProviderReply


class FixtureProvider:
    mode = "test"

    def __init__(self, case_id, fixture):
        self.case_id = case_id
        self.fixture = fixture
        self.calls = 0

    def describe(self, _image, _prompt):
        self.calls += 1
        if self.fixture["source"] == "injected_error":
            raise AgentFailure(self.fixture["code"], self.fixture["message"])
        if self.fixture["source"] != "fixed_response":
            raise AssertionError("样例预期在调用 Provider 前停止")
        return ProviderReply(
            json.dumps(self.fixture["batch"], ensure_ascii=False), "single-image-fixture",
            f"fixture-{self.case_id}", datetime(2026, 1, 1, tzinfo=UTC),
        )


def run_case(case, workspace):
    provider = FixtureProvider(case["id"], case["provider"])
    state = build_vision_agent(provider, workspace).invoke({"input": case["input"]})
    result = state["result"]
    actual = {
        "r01_state": result.response.state if result.response else None,
        "error_code": result.error.code if result.error else None,
        "provider_calls": provider.calls,
        "final_stage": state["trace"][-1],
    }
    return {
        **case, "actual": actual, "passed": actual == case["expected"],
        "trace": state["trace"], "result": result.model_dump(mode="json"),
    }


def main():
    cases = json.loads(SAMPLES.read_text(encoding="utf-8"))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=[case["id"] for case in cases], help="省略时运行全部四项")
    parser.add_argument("--output", type=Path, help="新建 JSON 报告，省略时输出到 stdout")
    args = parser.parse_args()
    workspace = Workspace(EXAMPLES)
    checks = [run_case(case, workspace) for case in cases if args.case in (None, case["id"])]
    report = {
        "mode": "offline_fixture", "real_model_called": False,
        "backend_acceptance_verified": False, "inventory_applied": False, "cases": checks,
    }
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output is None:
        sys.stdout.write(text)
    else:
        with args.output.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
    return int(not all(check["passed"] for check in checks))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
