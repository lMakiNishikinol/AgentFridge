"""进程外恢复真实文件 checkpoint 中的搜索预算、来源与模型回执。"""

import json
import os
import subprocess
import sys
from typing import TypedDict

from fridge_agents.orchestration.checkpoints import FileCheckpointSaver
from fridge_agents.planning.meal_extensions import MealPlanningWorkflow
from fridge_agents.planning.web_recipes import WebExplorer, WebLedger
from langgraph.graph import END, START, StateGraph
from test_c_planning import NOW
from test_meal_extensions import candidate, planner
from test_web_recipes import Port

pytest_plugins = ["test_c_planning"]


def test_json_checkpoint_restores_workflow_without_search_or_model(
    c_input, c_context, c_found, tmp_path
):
    c_found.items = []
    workflow = MealPlanningWorkflow(
        planner([candidate()]),
        web=WebExplorer(Port(), persist=lambda _: None, clock=lambda: NOW),
    )
    initial = WebLedger(
        task_id=c_input.request.task_id, context_id=c_context.context_id
    ).model_dump(mode="json")
    first = workflow.run(c_input, c_context, c_found, innovation=True, ledger=initial)
    payload = {
        "input": c_input.model_dump(mode="json"),
        "context": c_context.model_dump(mode="json"),
        "found": c_found.model_dump(mode="json"),
        "previous": first,
        "clock": NOW.isoformat(),
    }

    class Envelope(TypedDict):
        snapshot: dict

    graph = StateGraph(Envelope)
    graph.add_node("carry", lambda state: state)
    graph.add_edge(START, "carry")
    graph.add_edge("carry", END)
    directory = tmp_path / "checkpoint"
    graph.compile(checkpointer=FileCheckpointSaver(directory)).invoke(
        {"snapshot": payload}, {"configurable": {"thread_id": "meal-extension"}}
    )
    script = """
import json,sys
from datetime import datetime,timedelta
from pathlib import Path
from fridge_bridge.business import ContextResult
from fridge_bridge.contracts import digest
from fridge_agents.orchestration.checkpoints import FileCheckpointSaver
from fridge_agents.orchestration.meal import MealInput,RecipeSearchData
from fridge_agents.planning.meal_extensions import MealExtensionPlanner,MealPlanningWorkflow
from fridge_agents.planning.meal_evidence import PreparationCheck
from fridge_agents.planning.web_recipes import WebExplorer
payload=FileCheckpointSaver(Path(sys.argv[1])).get_tuple({"configurable":{"thread_id":"meal-extension"}}).checkpoint["channel_values"]["snapshot"]
value=MealInput.model_validate(payload["input"])
context=ContextResult.model_validate(payload["context"])
found=RecipeSearchData.model_validate(payload["found"])
now=datetime.fromisoformat(payload["clock"])
class Forbidden:
    def search(self,*args):raise AssertionError("duplicate search")
    def extract(self,*args):raise AssertionError("duplicate extract")
def forbidden_model(*args):raise AssertionError("duplicate paid model")
def check(raw,value,context):
    return PreparationCheck(candidate_hash=digest(raw),context_hash=digest(context.model_dump(mode="json")),input_version=value.scope.input_version,reference_id="preparation-fixture",assessed_at=now,valid_until=now+timedelta(hours=1),status="applicable")
workflow=MealPlanningWorkflow(MealExtensionPlanner(forbidden_model,preparation_port=check,clock=lambda:now),web=WebExplorer(Forbidden(),persist=lambda _:None,clock=lambda:now))
previous=payload["previous"]
result=workflow.run(value,context,found,innovation=True,ledger=previous["ledger"],receipt=previous["generation_receipt"])
assert result==previous
print(json.dumps({"restored":True,"search_count":result["ledger"]["search_count"],"extract_count":result["ledger"]["extract_count"]}))
"""
    run = subprocess.run(
        [sys.executable, "-B", "-c", script, str(directory)],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
        env={**os.environ, "PYTHONUTF8": "1"},
    )
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == {
        "restored": True,
        "search_count": 1,
        "extract_count": 1,
    }
