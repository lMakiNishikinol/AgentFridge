"""在沙箱里直连一次规划用的菜谱检索，打印查询与候选数。"""
import os

from fridge_agents.orchestration.meal_local import _recipe_searcher
import datetime
import uuid
from fridge_agents.orchestration.meal import MealInput, RetrievalPlan
from fridge_bridge.runtime import PlannerRequest


now = datetime.datetime.now(datetime.timezone.utc)
def iso(d):
    return (now + datetime.timedelta(seconds=d)).isoformat().replace("+00:00", "Z")


task = "task_" + uuid.uuid4().hex
ctx = "ctx_" + uuid.uuid4().hex
req = PlannerRequest(
    request_id="req_" + uuid.uuid4().hex, task_id=task, invocation_id="inv_" + uuid.uuid4().hex,
    context_id=ctx, execution_not_after=iso(150), reply_deadline_at=iso(300), agent="main",
    route_id="a3f18c02", thread_id="th_" + uuid.uuid4().hex, checkpoint_id="ckpt_" + uuid.uuid4().hex,
    query="今晚吃什么",
)
value = MealInput(request=req, scope={"household_id": os.environ.get("AF_PROBE_HOUSEHOLD", "home"), "task_id": task, "input_version": 1},
                  retrieval=RetrievalPlan(mode="dependent"), conditions={}, user_turns=[])
searcher = _recipe_searcher(os.environ)
result = searcher(value, "牛奶 土豆 家常菜")
print("ERROR", result.error)
print("ITEMS", len(result.data.items) if result.data else None)
print("RETRIEVAL", result.data.retrieval if result.data else None)
if result.data:
    print([item.recipe.get("name") for item in result.data.items])
