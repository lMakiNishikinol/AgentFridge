"""在沙箱里直接跑一次③画像提取，把模型原始输出打出来。"""
import json
import os

from fridge_agents.orchestration.health import build_chat
from fridge_agents.planning.health import PROMPT
from fridge_agents.planning.models import HealthExtraction
from fridge_agents.planning.skills import load_skill

chat = build_chat()
prompt = load_skill("household-profile-draft") + "\n" + PROMPT
data = {
    "query": "记住：我们全家都不吃香菜",
    "context": {"profile": None, "excluded_foods": [], "preferences": []},
}
content = chat(prompt + "\n\n用户输入（JSON）：\n" + json.dumps(data, ensure_ascii=False))
print("RAW_START")
print(content[:1500])
print("RAW_END")
try:
    HealthExtraction.model_validate(json.loads(content))
    print("VALIDATE ok")
except Exception as exc:
    print("VALIDATE FAIL", type(exc).__name__, str(exc)[:600])
