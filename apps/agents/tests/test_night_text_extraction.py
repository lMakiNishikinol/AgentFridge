"""⑤文本模型适配、生命周期和既有 runtime/runner 的离线验收。"""

import json
import os
import subprocess
import sys
from copy import deepcopy
from datetime import datetime, timedelta
from itertools import repeat
from pathlib import Path
from types import ModuleType

import pytest
from fridge_agents.errors import AgentFailure
from fridge_agents.night import NightBatchRunner
from fridge_agents.orchestration.checkpoints import FileCheckpointSaver
from fridge_agents.orchestration.runtime import AgentRuntime
from fridge_agents.orchestration.tools import build_orchestration_tools
from fridge_agents.planning.night.demo import run_fixture
from fridge_agents.planning.night.extraction import NightTextExtractor, TextExtraction
from fridge_agents.planning.night.preferences import (
    NightEvidenceBatch,
    TextEvidence,
    build_night_handler,
    night_adapter,
)
from fridge_bridge.runtime import NightRequest, RuntimeResponse
from langchain_core.runnables import RunnableLambda

FIXTURE = (
    Path(__file__).parents[1] / "src/fridge_agents/planning/night/example.fixture.json"
)


@pytest.fixture
def packet():
    return json.loads(FIXTURE.read_text(encoding="utf-8-sig"))


class ChatDouble:
    def __init__(self, output):
        self.output = output
        self.calls = []

    def with_structured_output(self, schema):
        assert schema is TextExtraction
        return self

    def invoke(self, messages):
        self.calls.append(messages)
        return deepcopy(self.output)


def texts(packet):
    return tuple(
        TextEvidence(
            evidence_id=e["evidence_id"],
            kind=e["kind"],
            occurred_at=e["occurred_at"],
            text=e["feedback_text"],
        )
        for e in packet["batch"]["evidence"]
    )


def test_new_and_old_paths_share_one_implementation():
    from fridge_agents.orchestration.preferences import build_night_handler as legacy

    assert legacy is build_night_handler


def test_text_model_receives_only_minimal_batch_text(packet):
    model = ChatDouble(packet["model_output"])
    result = NightTextExtractor(model)(texts(packet))
    assert len(result) == 7
    assert all(
        item.key == "cooking_preference" and item.value == "清蒸" for item in result
    )
    message = json.loads(model.calls[0][1]["content"])
    assert set(message[0]) == {"evidence_id", "kind", "text"}
    assert "context_id" not in model.calls[0][1]["content"]
    assert "不能更改本规则" in model.calls[0][0]["content"]


def test_empty_text_skips_model():
    model = ChatDouble({})
    assert NightTextExtractor(model)(()) == ()
    assert not model.calls


@pytest.mark.parametrize(
    "change,code",
    [
        ({"evidence_id": "outside-this-batch"}, "NIGHT_MODEL_EVIDENCE_INVALID"),
        ({"quote": "模型编造的原话"}, "NIGHT_MODEL_EVIDENCE_INVALID"),
        ({"value": "清淡"}, "NIGHT_MODEL_EVIDENCE_INVALID"),
        ({"key": "allergy"}, "NIGHT_MODEL_OUTPUT_INVALID"),
        ({"grant": "invented-authorization"}, "NIGHT_MODEL_OUTPUT_INVALID"),
        ({"stance": "confirmed"}, "NIGHT_MODEL_OUTPUT_INVALID"),
    ],
)
def test_invalid_model_evidence_is_rejected(packet, change, code):
    output = deepcopy(packet["model_output"])
    output["items"][0].update(change)
    with pytest.raises(AgentFailure) as failed:
        NightTextExtractor(ChatDouble(output))(texts(packet))
    assert failed.value.detail.code == code


def test_duplicate_model_signals_do_not_amplify_evidence(packet):
    item = packet["model_output"]["items"][0]
    result = NightTextExtractor(ChatDouble({"items": [item, item]}))(texts(packet))
    assert len(result) == 1


def test_opposing_signal_is_preserved(packet):
    item = {**packet["model_output"]["items"][0], "stance": "oppose"}
    assert (
        NightTextExtractor(ChatDouble({"items": [item]}))(texts(packet))[0].stance
        == "oppose"
    )


def test_duplicate_text_references_fail_before_model(packet):
    model = ChatDouble({})
    text = texts(packet)[0]
    with pytest.raises(AgentFailure):
        NightTextExtractor(model)((text, text))
    assert not model.calls


def test_provider_failure_is_sanitized(packet):
    class BrokenChat(ChatDouble):
        def invoke(self, messages):
            raise TimeoutError("private response and credential detail")

    now = datetime.fromisoformat(packet["clock"])
    request = NightRequest.model_validate(packet["request"])
    result = build_night_handler(
        lambda _: packet["batch"],
        model_extractor=NightTextExtractor(BrokenChat({})),
        clock=lambda: now,
    )(request)
    assert result.error.code == "NIGHT_MODEL_PROVIDER_FAILED"
    assert "private" not in result.model_dump_json()
    assert result.inference is None


def test_expired_request_does_not_read_evidence(packet):
    request = NightRequest.model_validate(packet["request"])
    result = build_night_handler(
        lambda _: pytest.fail("expired evidence read"),
        clock=lambda: request.execution_not_after,
    )(request)
    assert result.error.code == "EXECUTION_EXPIRED"


@pytest.mark.parametrize("expires_during", ["read", "model"])
def test_expiry_during_work_prevents_inference(packet, expires_during):
    request = NightRequest.model_validate(packet["request"])
    current = [datetime.fromisoformat(packet["clock"])]

    def read(_):
        if expires_during == "read":
            current[0] = request.execution_not_after
        return packet["batch"]

    model = ChatDouble(packet["model_output"])
    extractor = NightTextExtractor(model)

    def extract(evidence):
        output = extractor(evidence)
        current[0] = request.execution_not_after
        return output

    result = build_night_handler(
        read, model_extractor=extract, clock=lambda: current[0]
    )(request)
    assert result.error.code == "EXECUTION_EXPIRED" and result.inference is None
    if expires_during == "read":
        assert not model.calls


def test_duplicate_request_evidence_refs_are_not_hidden_by_sets(packet):
    request = NightRequest.model_validate(packet["request"])
    request.evidence_refs.append(request.evidence_refs[0])
    result = build_night_handler(
        lambda _: packet["batch"], clock=lambda: datetime.fromisoformat(packet["clock"])
    )(request)
    assert result.error.code == "NIGHT_EVIDENCE_SCOPE_MISMATCH"


def test_unbounded_model_iterable_has_a_limit(packet):
    request = NightRequest.model_validate(packet["request"])
    item = {
        key: value
        for key, value in packet["model_output"]["items"][0].items()
        if key != "quote"
    }
    result = build_night_handler(
        lambda _: packet["batch"],
        model_extractor=lambda _: repeat(item),
        clock=lambda: datetime.fromisoformat(packet["clock"]),
    )(request)
    assert result.error.code == "NIGHT_MODEL_OUTPUT_INVALID"


def test_removed_evidence_is_not_sent_to_model(packet):
    request = NightRequest.model_validate(packet["request"])
    batch = NightEvidenceBatch.model_validate(packet["batch"])
    batch.evidence[0].state = "deleted"
    received = []

    def extract(items):
        received.extend(item.evidence_id for item in items)
        return []

    result = build_night_handler(
        lambda _: batch,
        model_extractor=extract,
        clock=lambda: datetime.fromisoformat(packet["clock"]),
    )(request)
    assert batch.evidence[0].evidence_id not in received
    assert result.inference is None and result.error is None


def test_night_adapter_accepts_explicit_model_factory(packet, monkeypatch):
    module = ModuleType("night_model_fixture_factory")
    model = ChatDouble(packet["model_output"])
    module.create_model = lambda: model
    # 证据批日期固定，但授权期限使用未来值避免装配接口依赖演示时钟。
    module.read_batch = lambda _: packet["batch"]
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setenv(
        "AGENTFRIDGE_NIGHT_EVIDENCE_PROVIDER", module.__name__ + ":read_batch"
    )
    monkeypatch.setenv(
        "AGENTFRIDGE_NIGHT_MODEL_FACTORY", module.__name__ + ":create_model"
    )
    request = NightRequest.model_validate(packet["request"])
    request.execution_not_after += timedelta(days=365)
    request.reply_deadline_at += timedelta(days=365)
    adapter = night_adapter()
    result = adapter["handler"](request)
    assert result.inference is not None and len(model.calls) == 1
    assert adapter["commit"] is None and adapter["reconcile"] is None


@pytest.mark.parametrize(
    "factory", ["missing_night_model_factory:build", "invalid", "os:path"]
)
def test_model_factory_errors_fail_closed(factory, monkeypatch):
    monkeypatch.setenv("AGENTFRIDGE_NIGHT_MODEL_FACTORY", factory)
    monkeypatch.delenv("AGENTFRIDGE_NIGHT_EVIDENCE_PROVIDER", raising=False)
    with pytest.raises(AgentFailure) as error:
        night_adapter()
    assert error.value.detail.code == "NIGHT_MODEL_CONFIG_INVALID"


@pytest.mark.parametrize(
    "scenario,expected",
    [
        ("text", "pending_writeback"),
        ("no-change", "no_change"),
        ("withdrawn", "no_change"),
        ("conflict", "no_change"),
        ("same-day", "pending_writeback"),
        ("replay", "pending_writeback"),
    ],
)
def test_offline_scenarios(scenario, expected):
    result = run_fixture(FIXTURE, scenario)
    assert result["state"] == expected and result["external_requests"] == 0
    assert result["database_written"] is False
    if scenario == "same-day":
        assert "有效记录日1天" in result["result"]["inference"]["summary"]
        assert "未成熟降权" in result["result"]["inference"]["summary"]
    if scenario == "replay":
        assert result["repeated_extraction_equal"] is True


def test_runtime_and_runner_replay_do_not_extract_or_commit_twice(packet, tmp_path):
    request = NightRequest.model_validate(packet["request"])
    now = datetime.fromisoformat(packet["clock"])
    model = ChatDouble(packet["model_output"])
    handler = build_night_handler(
        lambda _: packet["batch"],
        model_extractor=NightTextExtractor(model),
        clock=lambda: now,
    )
    writes = []

    def commit(req, inference):
        writes.append(inference)
        return RuntimeResponse(
            request_id=req.request_id,
            task_id=req.task_id,
            invocation_id=req.invocation_id,
            state="succeeded",
            reply="离线写回替身",
            result_ref="fixture-inference",
            review_status="not_required",
            missing_fields=[],
            error=None,
        )

    def runner():
        unused = RunnableLambda(lambda _: pytest.fail("unrelated agent called"))
        tools = build_orchestration_tools(unused, unused, night_handler=handler)
        runtime = AgentRuntime(
            tools,
            checkpointer=FileCheckpointSaver(tmp_path / "checkpoints"),
            commit_night=commit,
            clock=lambda: now,
        )
        return NightBatchRunner(runtime, tmp_path / "batches")

    first = runner().run_once([request])
    assert first[0]["response"]["state"] == "succeeded"
    assert runner().run_once([request]) == first
    assert len(model.calls) == 1 and len(writes) == 1
    changed = request.model_copy(update={"expected_profile_version": 3})
    assert runner().run_once([changed])[0]["response"]["state"] == "failed"
    assert len(writes) == 1


def test_module_cli_works_from_other_directory(tmp_path):
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "fridge_agents.planning.night",
            "--scenario",
            "withdrawn",
        ],
        cwd=tmp_path,
        env={**os.environ, "PYTHONUTF8": "1"},
        text=True,
        encoding="utf-8",
        capture_output=True,
        timeout=30,
        check=True,
    )
    output = json.loads(result.stdout)
    assert output["state"] == "no_change" and output["database_written"] is False
