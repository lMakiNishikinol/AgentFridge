"""云端入口授权装配和独立夜间调度边界。"""

import asyncio

import httpx
import pytest
from fridge_bridge.business import InferencePayload
from test_main_runtime import clock as clock
from test_main_runtime import main_input as main_input
from test_meal_orchestration import candidates as candidates
from test_meal_orchestration import context as context
from test_meal_orchestration import services as services
from test_orchestration import assemble_tools as assemble_tools
from test_orchestration import identity as identity
from test_orchestration import night_request as night_request
from test_orchestration import planner_request as planner_request

from fridge_agents.orchestration.agentarts import create_agentarts_app
from fridge_agents.orchestration.checkpoints import FileCheckpointSaver
from fridge_agents.orchestration.graph import _response
from fridge_agents.orchestration.main import MainServices
from fridge_agents.orchestration.meal import RetrievalPlan, build_meal_graph
from fridge_agents.orchestration.night import NightBatchRunner
from fridge_agents.orchestration.runtime import AgentRuntime
from fridge_agents.orchestration.tools import NightResult


class LocalSDKApp:
    def entrypoint(self, handler):
        self.handler = handler
        return handler

    def ping(self, handler):
        self.health = handler
        return handler


def test_sdk_entrypoint_authorizes_before_dispatch(assemble_tools, main_input, clock):
    assemble, _ = assemble_tools
    runtime = AgentRuntime(assemble(), clock=clock)
    seen = []

    def authorize(command, context):
        seen.append(context)
        return command

    app = create_agentarts_app(runtime, authorize, app_factory=LocalSDKApp)
    response = asyncio.run(
        app.handler({"entry": "R02", "input": main_input.model_dump(mode="json")}, "trusted-context")
    )
    assert seen == ["trusted-context"]
    assert response["error"]["code"] == "CONTRACT_NOT_ENABLED"
    assert app.health() == "Healthy"


def test_real_agentarts_sdk_http_invocation(assemble_tools, main_input, clock):
    pytest.importorskip("agentarts.sdk")
    assemble, _ = assemble_tools
    app = create_agentarts_app(AgentRuntime(assemble(), clock=clock), lambda command, context: command)

    async def request():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://agentarts"
        ) as client:
            response = await client.post(
                "/invocations", json={"entry": "R02", "input": main_input.model_dump(mode="json")}
            )
            assert response.status_code == 200
            assert response.json()["error"]["code"] == "CONTRACT_NOT_ENABLED"

    asyncio.run(request())


def test_night_disabled_batches_are_not_consumed(assemble_tools, night_request, tmp_path, clock):
    assemble, _ = assemble_tools
    runner = NightBatchRunner(AgentRuntime(assemble(), clock=clock), tmp_path)
    assert runner.run_once([night_request]) == [{"batch_id": "batch-1", "state": "disabled"}]
    assert list(tmp_path.glob("*.json")) == []


@pytest.mark.parametrize("mode", ["parallel", "dependent"])
def test_real_sdk_invokes_fixed_meal_workflow(assemble_tools, main_input, clock, services, mode):
    pytest.importorskip("agentarts.sdk")
    assemble, _ = assemble_tools
    runtime = AgentRuntime(
        assemble(),
        MainServices(
            meal_graph=build_meal_graph(services).compile(),
            retrieval=lambda value: RetrievalPlan(mode=mode, query="fixture" if mode == "parallel" else None),
        ),
        clock=clock,
    )
    app = create_agentarts_app(runtime, lambda command, context: command)

    async def request():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://agentarts"
        ) as client:
            response = await client.post(
                "/invocations", json={"entry": "R02", "input": main_input.model_dump(mode="json")}
            )
            assert response.status_code == 200
            assert response.json()["state"] == "succeeded"
            assert response.json()["reply"] == "番茄炒蛋"

    asyncio.run(request())


def test_night_no_change_receipt_survives_restart(assemble_tools, night_request, tmp_path, clock):
    assemble, _ = assemble_tools
    calls = []

    def night(request):
        calls.append(request.batch_id)
        return NightResult()

    first = NightBatchRunner(AgentRuntime(assemble(night_handler=night), clock=clock), tmp_path)
    assert first.run_once([night_request])[0]["response"]["state"] == "succeeded"
    second = NightBatchRunner(AgentRuntime(assemble(night_handler=night), clock=clock), tmp_path)
    assert second.run_once([night_request])[0]["response"]["state"] == "succeeded"
    assert calls == ["batch-1"]


def test_night_recovers_extracted_inference_before_retrying_commit(
    assemble_tools, night_request, tmp_path, clock
):
    assemble, _ = assemble_tools
    calls = []
    inference = InferencePayload(
        summary="固定样例",
        evidence_ids=["event-1"],
        inferred_updates=[{"key": "food_preference", "value": "清淡", "evidence_ids": ["event-1"]}],
    )

    def extract(request):
        calls.append(request.batch_id)
        return NightResult(inference=inference)

    def unavailable(*args):
        raise OSError("模拟写回服务中断")

    first = AgentRuntime(
        assemble(night_handler=extract),
        checkpointer=FileCheckpointSaver(tmp_path),
        commit_night=unavailable,
        clock=clock,
    )
    with pytest.raises(OSError):
        first.night(night_request)

    def commit(request, result):
        assert result == inference
        return _response(request, reply="固定写回完成")

    second = AgentRuntime(
        assemble(night_handler=extract),
        checkpointer=FileCheckpointSaver(tmp_path),
        commit_night=commit,
        clock=clock,
    )
    assert second.night(night_request).state == "succeeded"
    assert second.night(night_request).state == "succeeded"
    assert calls == ["batch-1"]
