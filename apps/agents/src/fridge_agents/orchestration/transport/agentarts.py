"""AgentArts SDK 入口装配，平台授权及媒体解析由应用工厂注入。"""

import asyncio
import json
import os
import traceback
from collections.abc import Callable
from typing import Literal

from fridge_bridge.contracts import DTO
from fridge_bridge.night_learning import NightComputeRequest
from pydantic import Field, JsonValue

from fridge_agents.orchestration.runtime import AgentRuntime

# 平台只回 "ERROR: None"，异常正文在平台侧看不到；落盘后可用 runtime exec-command 读回。
ERROR_LOG = os.environ.get("AGENTFRIDGE_ERROR_LOG", "/tmp/invoke-errors.log")


class Invocation(DTO):
    entry: Literal["R01", "R02", "review", "night", "resume"]
    input: dict[str, JsonValue] = Field(default_factory=dict)


def create_agentarts_app(
    runtime: AgentRuntime, authorize: Callable, *, app_factory=None
):
    """authorize 返回经平台身份核对后的 Invocation，包括可信家庭作用域。"""
    if app_factory is None:
        from agentarts.sdk import AgentArtsRuntimeApp

        app_factory = AgentArtsRuntimeApp
    app = app_factory()

    def dispatch(payload, context):
        command = Invocation.model_validate(
            authorize(Invocation.model_validate(payload), context)
        )
        if command.entry == "R01":
            response = runtime.recognize(command.input)
        elif command.entry == "R02":
            response = runtime.plan(command.input)
        elif command.entry == "review":
            # 平台授权信封是 {scope, request}，运行时只接受扁平的请求 DTO。
            response = runtime.review(command.input.get("request", command.input))
        elif command.entry == "night":
            request = command.input.get("request", command.input)
            if (
                isinstance(request, dict)
                and request.get("contract_version") == "night-learning-1"
            ):
                response = runtime.compute_night(
                    NightComputeRequest.model_validate(request).workset
                )
            else:
                response = runtime.night(request)
        else:
            response = runtime.resume(command.input["original"], command.input["reply"])
        return response.model_dump(mode="json")

    @app.entrypoint
    async def handle(payload, context=None):
        try:
            return await asyncio.to_thread(dispatch, payload, context)
        except Exception:
            try:
                with open(ERROR_LOG, "a", encoding="utf-8") as log:
                    log.write(json.dumps(payload, ensure_ascii=False)[:4000] + "\n")
                    traceback.print_exc(file=log)
                    log.write("\n")
            except OSError:
                pass
            raise

    @app.ping
    def ping():
        return "Healthy"

    return app
