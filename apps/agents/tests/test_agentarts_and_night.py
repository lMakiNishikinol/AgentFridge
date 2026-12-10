"""云端入口授权装配和独立夜间调度边界。"""

import asyncio
from datetime import timedelta

import httpx
import pytest
from fridge_agents.deploy.auth import (
    Authorization,
    StaticAuthorizationRegistry,
    build_authorizer,
)
from fridge_agents.errors import AgentFailure
from fridge_agents.night import NightBatchRunner
from fridge_agents.orchestration.checkpoints import FileCheckpointSaver
from fridge_agents.orchestration.graph import _response
from fridge_agents.orchestration.main import MainServices
from fridge_agents.orchestration.meal import RetrievalPlan, build_meal_graph
from fridge_agents.orchestration.runtime import AgentRuntime
from fridge_agents.orchestration.tools import NightResult
from fridge_agents.orchestration.transport.adapters import ToolExecutor
from fridge_agents.orchestration.transport.agentarts import create_agentarts_app
from fridge_bridge.business import InferencePayload
from fridge_bridge.contracts import ErrorBody, digest
from fridge_bridge.night_learning import (
    FrozenNightWorkset,
    LearningView,
    NightComputeRequest,
    NightLearningComputation,
)
from langgraph.checkpoint.memory import InMemorySaver
from test_main_runtime import clock as clock
from test_main_runtime import main_input as main_input
from test_meal_orchestration import candidates as candidates
from test_meal_orchestration import context as context
from test_meal_orchestration import services as services
from test_orchestration import assemble_tools as assemble_tools
from test_orchestration import identity as identity
from test_orchestration import night_request as night_request
from test_orchestration import planner_request as planner_request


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


@pytest.mark.parametrize("entry", ["R01", "R02", "review", "night", "resume"])
def test_sdk_authorization_failure_never_dispatches(assemble_tools, clock, monkeypatch, entry):
    assemble, _ = assemble_tools
    runtime = AgentRuntime(assemble(), clock=clock)

    def denied(command, context):
        raise PermissionError("未授权")

    def unexpected(*args):
        pytest.fail("授权失败后不能调用运行时")

    for method in ("recognize", "plan", "review", "night", "resume"):
        monkeypatch.setattr(runtime, method, unexpected)
    app = create_agentarts_app(runtime, denied, app_factory=LocalSDKApp)
    with pytest.raises(PermissionError):
        asyncio.run(app.handler({"entry": entry, "input": {}}, "untrusted"))


def test_sdk_v2_night_passes_the_authorized_frozen_batch(assemble_tools, clock):
    assemble, _ = assemble_tools
    seen = []

    def compute(workset):
        seen.append(workset)
        return NightLearningComputation(
            snapshot_ref=workset.snapshot_ref, reviewed=(), delta=None
        )

    runtime = AgentRuntime(assemble(), clock=clock, night_compute=compute)
    registry = StaticAuthorizationRegistry(
        {
            "scheduler": Authorization(
                "scheduler", "home", "context", frozenset({"night"}), task_id="batch"
            ),
        }
    )
    authorize = build_authorizer(registry, None, "principal")
    app = create_agentarts_app(runtime, authorize, app_factory=LocalSDKApp)
    now = clock()
    workset = FrozenNightWorkset(
        batch_id="batch",
        snapshot_ref="snapshot",
        household_id="home",
        cursor_from=0,
        cursor_to=0,
        profile_version=0,
        learning_version=0,
        expires_at=now + timedelta(minutes=10),
        as_of=now.date(),
        current=(),
        changes=(),
        reviewed=(),
        previous=LearningView(),
    )
    request = NightComputeRequest(
        contract_version="night-learning-1",
        context_id="context",
        task_id="batch",
        workset=workset,
    )
    input_value = {
        "scope": {"household_id": "home"},
        "request": request.model_dump(mode="json"),
    }
    envelope = {"entry": "night", "input": input_value}
    response = asyncio.run(app.handler(envelope, {"principal": "scheduler"}))
    assert response == {"snapshot_ref": "snapshot", "reviewed": [], "delta": None}

    input_value["request"]["workset"]["batch_id"] = "other-batch"
    with pytest.raises(AgentFailure, match="证据工作集与授权批次不一致"):
        asyncio.run(app.handler(envelope, {"principal": "scheduler"}))
    assert seen == [workset]


@pytest.mark.parametrize("entry", ["night", "review"])
def test_sdk_scope_entries_hand_over_the_request_envelope(assemble_tools, clock, monkeypatch, entry):
    """平台信封是 {scope, request}；运行时只接受扁平的请求 DTO。"""
    assemble, _ = assemble_tools
    runtime = AgentRuntime(assemble(), clock=clock)
    request = {"request_id": "request-1", "task_id": "task-1"}
    seen = []

    class Stub:
        def model_dump(self, mode):
            return {"seen": seen[-1]}

    def capture(value):
        seen.append(value)
        return Stub()

    monkeypatch.setattr(runtime, entry, capture)
    app = create_agentarts_app(runtime, lambda command, context: command, app_factory=LocalSDKApp)
    response = asyncio.run(
        app.handler(
            {"entry": entry, "input": {"scope": {"household_id": "house-1"}, "request": request}},
            "trusted-context",
        )
    )

    assert seen == [request]
    assert response == {"seen": request}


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


@pytest.mark.parametrize("reconciliation", ["committed", "not_started"])
@pytest.mark.parametrize("callback_result", ["returned", "raised"])
def test_night_unknown_commit_reconciles_after_restart_without_reextracting(
    assemble_tools, night_request, tmp_path, clock, reconciliation, callback_result
):
    assemble, _ = assemble_tools
    extractions, sent, reconciled = [], [], []
    inference = InferencePayload(
        summary="固定偏好",
        evidence_ids=["event-1"],
        inferred_updates=[{"key": "food_preference", "value": "清淡", "evidence_ids": ["event-1"]}],
    )

    def extract(request):
        extractions.append(request.batch_id)
        return NightResult(inference=inference)

    def success():
        return {
            "ok": True,
            "request_id": night_request.request_id,
            "error": None,
            "data": {
                "result_ref": "night-draft",
                "batch_id": night_request.batch_id,
                "outcome": "changed",
                "profile_version": 3,
            },
        }

    def transport(name, call):
        sent.append(call)
        if len(sent) == 1:
            raise httpx.ReadTimeout("首次写回回执丢失")
        return success()

    def reconcile(name, call):
        assert call == sent[0]
        reconciled.append(call)
        if len(reconciled) == 1:
            return None
        if reconciliation == "not_started":
            return {
                "ok": False,
                "request_id": night_request.request_id,
                "data": None,
                "error": {"code": "NOT_STARTED", "message": "确认未开始"},
            }
        return success()

    def commit(request, payload):
        assert payload == inference
        executor = ToolExecutor(
            tmp_path / "operations",
            request.request_id,
            request.context_id,
            transport,
            reconcile=reconcile,
        )
        result = executor.execute(
            "fridge_profile_commit",
            {
                "result_ref": "night-draft",
                "expected_proposal_version": 1,
                "payload_hash": digest(payload.model_dump(mode="json")),
                "batch_id": request.batch_id,
                "expected_profile_version": request.expected_profile_version,
            },
            logical_id="night-commit",
        )
        if callback_result == "raised" and not reconciled:
            raise OSError("回调中断，写回结果未确认")
        return _response(request, reply="已写回") if result.ok else _response(request, error=result.error)

    def runner():
        return NightBatchRunner(
            AgentRuntime(
                assemble(night_handler=extract),
                checkpointer=FileCheckpointSaver(tmp_path / "checkpoints"),
                commit_night=commit,
                clock=clock,
            ),
            tmp_path / "batches",
        )

    first = runner()
    if callback_result == "raised":
        # 逐请求隔离后，单批异常不再向调度器抛出，而是形成失败回执；
        # 但运行时内部的待写回状态必须保留，后续可继续对账。
        receipt = first.run_once([night_request])[0]["response"]
        assert receipt["state"] == "failed"
        assert receipt["error"]["code"] == "NIGHT_BATCH_FAILED"
    else:
        assert first.run_once([night_request])[0]["response"]["error"]["code"] == "OUTCOME_UNKNOWN"
    missing_commit = AgentRuntime(
        assemble(night_handler=extract),
        checkpointer=FileCheckpointSaver(tmp_path / "checkpoints"),
        clock=clock,
    )
    assert missing_commit.night(night_request).error.code == "OUTCOME_UNKNOWN"
    with pytest.raises(ValueError, match="NIGHT_BATCH_CONFLICT"):
        first.runtime.night(night_request.model_copy(update={"expected_profile_version": 3}))
    assert runner().run_once([night_request])[0]["response"]["error"]["code"] == "OUTCOME_UNKNOWN"
    assert len(sent) == 1
    response = runner().run_once([night_request])[0]["response"]
    assert response["state"] == "succeeded"
    assert runner().run_once([night_request])[0]["response"] == response
    assert extractions == [night_request.batch_id]
    assert len(sent) == (2 if reconciliation == "not_started" else 1)
    assert all(call == sent[0] for call in [*sent, *reconciled])


@pytest.mark.parametrize("outcome", ["committed", "not_started", "unavailable"])
@pytest.mark.parametrize("callback_result", ["returned", "raised"])
@pytest.mark.parametrize("checkpoint_kind", ["memory", "file"])
def test_expired_unknown_night_commit_only_reconciles(
    assemble_tools, night_request, tmp_path, clock, outcome, callback_result, checkpoint_kind
):
    assemble, _ = assemble_tools
    extractions, sent, reconciled = [], [], []
    inference = InferencePayload(
        summary="固定偏好",
        evidence_ids=["event-1"],
        inferred_updates=[{"key": "food_preference", "value": "清淡", "evidence_ids": ["event-1"]}],
    )

    def extract(request):
        extractions.append(request.batch_id)
        return NightResult(inference=inference)

    def transport(name, call):
        sent.append(call)
        raise httpx.ReadTimeout("回执丢失")

    def reconcile(name, call):
        reconciled.append(call)
        assert call == sent[0]
        if outcome == "not_started":
            return {
                "ok": False,
                "request_id": night_request.request_id,
                "data": None,
                "error": {"code": "NOT_STARTED", "message": "确认未开始"},
            }
        return {
            "ok": True,
            "request_id": night_request.request_id,
            "error": None,
            "data": {
                "result_ref": "night-draft",
                "batch_id": night_request.batch_id,
                "outcome": "changed",
                "profile_version": 3,
            },
        }

    def commit(request, payload, *, reconcile_only=False):
        executor = ToolExecutor(
            tmp_path / "operations",
            request.request_id,
            request.context_id,
            transport,
            reconcile=reconcile,
        )
        result = executor.execute(
            "fridge_profile_commit",
            {
                "result_ref": "night-draft",
                "expected_proposal_version": 1,
                "payload_hash": digest(payload.model_dump(mode="json")),
                "batch_id": request.batch_id,
                "expected_profile_version": request.expected_profile_version,
            },
            logical_id="night-commit",
            reconcile_only=reconcile_only,
        )
        if callback_result == "raised" and not reconcile_only:
            raise OSError("写回执行后回调中断")
        return _response(request, reply="已写回") if result.ok else _response(request, error=result.error)

    memory = InMemorySaver()

    def runtime(**kwargs):
        return AgentRuntime(
            assemble(night_handler=extract),
            checkpointer=(
                memory if checkpoint_kind == "memory" else FileCheckpointSaver(tmp_path / "checkpoints")
            ),
            commit_night=commit,
            **kwargs,
        )

    if callback_result == "raised":
        with pytest.raises(OSError):
            runtime(clock=clock).night(night_request)
        unknown = _response(
            night_request,
            error=ErrorBody(code="OUTCOME_UNKNOWN", message="夜间写回结果未确认，请沿原操作标识对账"),
        )
    else:
        unknown = runtime(clock=clock).night(night_request)
    assert unknown.error.code == "OUTCOME_UNKNOWN"

    # 过期且无只读对账器时保留待核对结果，不能重新发送。
    def expired():
        return night_request.execution_not_after

    if outcome == "unavailable":
        assert runtime(clock=expired).night(night_request) == unknown
        assert runtime(clock=expired).night(night_request) == unknown
        assert len(sent) == 1 and reconciled == []
        assert extractions == [night_request.batch_id]
        return
    restored = runtime(
        clock=expired,
        reconcile_night=lambda request, payload: commit(request, payload, reconcile_only=True),
    )
    response = restored.night(night_request)
    if outcome == "committed":
        assert response.state == "succeeded"
    else:
        assert response.error.code == "NOT_STARTED"
    assert restored.night(night_request) == response
    assert len(sent) == len(reconciled) == len(extractions) == 1


@pytest.mark.parametrize("checkpoint_kind", ["memory", "file"])
def test_failed_night_callback_without_a_registered_send_only_reconciles_after_expiry(
    assemble_tools, night_request, tmp_path, clock, checkpoint_kind
):
    assemble, _ = assemble_tools
    calls = []
    inference = InferencePayload(
        summary="固定偏好",
        evidence_ids=["event-1"],
        inferred_updates=[{"key": "food_preference", "value": "清淡", "evidence_ids": ["event-1"]}],
    )
    memory = InMemorySaver()

    def extract(request):
        calls.append("extract")
        return NightResult(inference=inference)

    def before_send(*args):
        calls.append("commit")
        raise OSError("尚未登记或发送工具调用时中断")

    def unexpected(*args):
        pytest.fail("过期恢复不能发送或对账不存在的操作")

    def reconcile(request, payload):
        calls.append("reconcile")
        assert payload == inference
        executor = ToolExecutor(
            tmp_path / "operations", request.request_id, request.context_id, unexpected, reconcile=unexpected
        )
        result = executor.execute(
            "fridge_profile_commit",
            {
                "result_ref": "night-draft",
                "expected_proposal_version": 1,
                "payload_hash": digest(payload.model_dump(mode="json")),
                "batch_id": request.batch_id,
                "expected_profile_version": request.expected_profile_version,
            },
            logical_id="night-commit",
            reconcile_only=True,
        )
        assert result.error.code == "OUTCOME_UNKNOWN"
        return _response(request, error=result.error)

    def runtime(**kwargs):
        return AgentRuntime(
            assemble(night_handler=extract),
            checkpointer=(
                memory if checkpoint_kind == "memory" else FileCheckpointSaver(tmp_path / "checkpoints")
            ),
            commit_night=before_send,
            **kwargs,
        )

    with pytest.raises(OSError):
        runtime(clock=clock).night(night_request)

    def expired():
        return night_request.execution_not_after

    restored = runtime(clock=expired, reconcile_night=reconcile)
    assert restored.night(night_request).error.code == "OUTCOME_UNKNOWN"
    assert restored.night(night_request).error.code == "OUTCOME_UNKNOWN"
    assert list((tmp_path / "operations").iterdir()) == []
    assert calls == ["extract", "commit", "reconcile", "reconcile"]


def test_expiry_during_extraction_never_starts_or_reconciles_commit(
    assemble_tools, night_request, tmp_path, clock
):
    assemble, _ = assemble_tools
    now = [clock()]
    calls = []

    def extract(request):
        calls.append("extract")
        now[0] = request.execution_not_after
        return NightResult(
            inference=InferencePayload(
                summary="固定偏好",
                evidence_ids=["event-1"],
                inferred_updates=[{"key": "food_preference", "value": "清淡", "evidence_ids": ["event-1"]}],
            )
        )

    def unexpected(*args):
        pytest.fail("提取期间过期且写回尚未启动时，不能发送或对账")

    def runtime():
        return AgentRuntime(
            assemble(night_handler=extract),
            checkpointer=FileCheckpointSaver(tmp_path),
            commit_night=unexpected,
            reconcile_night=unexpected,
            clock=lambda: now[0],
        )

    response = runtime().night(night_request)
    assert response.error.code == "EXECUTION_EXPIRED"
    assert runtime().night(night_request) == response
    assert calls == ["extract"]


def test_unknown_extraction_does_not_start_a_commit(assemble_tools, night_request, tmp_path, clock):
    assemble, _ = assemble_tools
    calls = []

    def extract(request):
        calls.append("extract")
        return NightResult(error=ErrorBody(code="OUTCOME_UNKNOWN", message="提取失败"))

    def commit(*args):
        pytest.fail("没有提取结果，不能写回")

    for _ in range(2):
        runtime = AgentRuntime(
            assemble(night_handler=extract),
            checkpointer=FileCheckpointSaver(tmp_path),
            commit_night=commit,
            clock=clock,
        )
        assert runtime.night(night_request).error.code == "OUTCOME_UNKNOWN"
    assert calls == ["extract"]


def test_night_resumes_when_extraction_did_not_finish(assemble_tools, night_request, tmp_path, clock):
    assemble, _ = assemble_tools
    calls = []

    def extract(request):
        calls.append(request.batch_id)
        if len(calls) == 1:
            raise OSError("提取尚未完成")
        return NightResult()

    def runtime():
        return AgentRuntime(
            assemble(night_handler=extract), checkpointer=FileCheckpointSaver(tmp_path), clock=clock
        )

    with pytest.raises(OSError):
        runtime().night(night_request)
    assert runtime().night(night_request).state == "succeeded"
    assert runtime().night(night_request).state == "succeeded"
    assert calls == [night_request.batch_id, night_request.batch_id]
