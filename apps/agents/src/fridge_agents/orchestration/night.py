"""独立夜间批次调度的调用侧，证据读取和数据库提交通过适配器提供。"""

import json
from collections.abc import Iterable
from pathlib import Path

from fridge_bridge.contracts import digest
from fridge_bridge.runtime import NightRequest, RuntimeResponse

from fridge_agents.orchestration.checkpoints import FileCheckpointSaver
from fridge_agents.orchestration.runtime import AgentRuntime


class NightBatchRunner:
    def __init__(self, runtime: AgentRuntime, directory: Path):
        self.runtime = runtime
        self.directory = directory.resolve()
        self.directory.mkdir(parents=True, exist_ok=True)

    def run_once(self, requests: Iterable[NightRequest]) -> list[dict]:
        results = []
        for request in requests:
            request = NightRequest.model_validate(request)
            if "night" not in self.runtime.tools.enabled:
                results.append({"batch_id": request.batch_id, "state": "disabled"})
                continue
            key = digest([request.context_id, request.batch_id])
            path = self.directory / f"{key}.json"
            packet = request.model_dump(mode="json")
            if path.exists():
                stored = json.loads(path.read_text(encoding="utf-8"))
                if stored["request"] != packet:
                    raise ValueError("NIGHT_BATCH_CONFLICT")
                if stored["result"] is not None:
                    response = RuntimeResponse.model_validate(stored["result"])
                    results.append(
                        {"batch_id": request.batch_id, "response": response.model_dump(mode="json")}
                    )
                    continue
            else:
                FileCheckpointSaver._write(path, {"request": packet, "result": None}, replace=False)
            response = self.runtime.night(request)
            if response.state == "succeeded":
                FileCheckpointSaver._write(
                    path, {"request": packet, "result": response.model_dump(mode="json")}
                )
            results.append({"batch_id": request.batch_id, "response": response.model_dump(mode="json")})
        return results
