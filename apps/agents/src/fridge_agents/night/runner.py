"""独立夜间批次调度的调用侧，证据读取和数据库提交通过适配器提供。"""

import json
from collections.abc import Iterable
from pathlib import Path

from fridge_bridge.contracts import ErrorBody, digest
from fridge_bridge.runtime import NightRequest, RuntimeResponse

from fridge_agents.errors import AgentFailure
from fridge_agents.orchestration.checkpoints import FileCheckpointSaver
from fridge_agents.orchestration.runtime import AgentRuntime


class NightBatchRunner:
    def __init__(self, runtime: AgentRuntime, directory: Path):
        self.runtime = runtime
        self.directory = directory.resolve()
        self.directory.mkdir(parents=True, exist_ok=True)

    def run_once(self, requests: Iterable[NightRequest]) -> list[dict]:
        results = []
        for value in requests:
            request = None
            try:
                request = NightRequest.model_validate(value)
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
                            {
                                "batch_id": request.batch_id,
                                "response": response.model_dump(mode="json"),
                            }
                        )
                        continue
                else:
                    FileCheckpointSaver._write(
                        path, {"request": packet, "result": None}, replace=False
                    )
                response = self.runtime.night(request)
                if response.state == "succeeded":
                    FileCheckpointSaver._write(
                        path,
                        {"request": packet, "result": response.model_dump(mode="json")},
                    )
            except Exception as exc:  # noqa: BLE001 - 单家庭失败不得阻断其余批次
                if request is None:
                    results.append({"batch_id": None, "state": "invalid"})
                    continue
                if isinstance(exc, AgentFailure):
                    error = ErrorBody(
                        code=exc.detail.code,
                        message=exc.detail.message,
                    )
                else:
                    error = ErrorBody(
                        code="NIGHT_BATCH_FAILED",
                        message="夜间批次处理失败",
                    )
                response = RuntimeResponse(
                    request_id=request.request_id,
                    task_id=request.task_id,
                    invocation_id=request.invocation_id,
                    state="failed",
                    reply=None,
                    result_ref=None,
                    review_status="failed",
                    missing_fields=[],
                    error=error,
                )
            results.append(
                {"batch_id": request.batch_id, "response": response.model_dump(mode="json")}
            )
        return results
