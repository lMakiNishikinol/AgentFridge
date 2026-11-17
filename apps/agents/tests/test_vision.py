"""不联网、不调用收费模型；验证证据关联、未知、失败与多帧边界。"""

import hashlib
import json
from datetime import UTC, datetime

import pytest
from fridge_bridge.vision import VisionRequest
from PIL import Image
from pydantic import ValidationError

from fridge_agents.errors import AgentFailure
from fridge_agents.vision.graph import build_vision_agent
from fridge_agents.vision.providers import BailianCLIProvider, ProviderReply, ReplayProvider, read_completion


class StubProvider:
    mode = "test"

    def __init__(self, content=None, error=None):
        self.content = content
        self.error = error
        self.calls = 0

    def describe(self, image, prompt):
        self.calls += 1
        if self.error:
            raise self.error
        assert "食品识别" in prompt.to_string()
        return ProviderReply(self.content, "test-model", "test-id", datetime.now(UTC))


@pytest.fixture
def vision_input(workspace):
    image = workspace.root / "image.png"
    Image.new("RGB", (12, 12), "green").save(image)
    return {"request": {
        "request_id": "r1", "task_id": "t1", "event_id": "e1",
        "observed_event_version": 1, "inference_run_id": "infer1",
        "images": [{"frame_id": "f1", "media_ref": "m1",
                    "sha256": hashlib.sha256(image.read_bytes()).hexdigest()}],
    }, "local_images": {"m1": image}}


def food_json(**changes):
    food = {"food_name": "西红柿", "category": "蔬菜", "count": 2,
            "status": "identified", "alternatives": [], "reason": "测试输入"}
    food.update(changes)
    return json.dumps({"foods": [food]}, ensure_ascii=False)


def test_named_food_maps_to_correlated_r01(workspace, vision_input):
    state = build_vision_agent(StubProvider(food_json()), workspace).invoke({"input": vision_input})
    result = state["result"]
    assert result.error is None
    assert result.response.event_id == "e1"
    assert result.response.items[0].name == "番茄"
    assert result.response.items[0].quantity == "2"
    assert result.response.items[0].unit == "piece"
    assert result.response.items[0].evidence_frame_ids == ["f1"]


def test_uncertain_name_and_unknown_count_preserved(workspace, vision_input):
    provider = StubProvider(food_json(food_name="不确定", category="不确定", count=None,
                                      status="uncertain", alternatives=["菠菜", "小白菜"]))
    result = build_vision_agent(provider, workspace).invoke({"input": vision_input})["result"]
    assert result.response.state == "needs_input"
    assert result.response.items[0].name is None
    assert result.response.items[0].quantity is None
    assert result.foods[0].alternatives == ["菠菜", "小白菜"]


def test_model_failure_is_not_empty_food_success(workspace, vision_input):
    provider = StubProvider(error=AgentFailure("AUTH_FAILED", "认证失效"))
    result = build_vision_agent(provider, workspace).invoke({"input": vision_input})["result"]
    assert result.error.code == "AUTH_FAILED"
    assert result.response is None


@pytest.mark.parametrize("content", ["not json", food_json(count=0), food_json(count=True),
                                    food_json(status="uncertain"), food_json(count="2")])
def test_invalid_model_output_is_error(content, workspace, vision_input):
    result = build_vision_agent(StubProvider(content), workspace).invoke({"input": vision_input})["result"]
    assert result.error.code == "INVALID_MODEL_JSON"


def test_no_food_is_distinct_state(workspace, vision_input):
    result = build_vision_agent(StubProvider('{"foods": []}'), workspace).invoke({"input": vision_input})["result"]
    assert result.response.state == "no_food_evidence"


def test_tampered_image_rejected_before_call(workspace, vision_input):
    vision_input["request"]["images"][0]["sha256"] = "0" * 64
    provider = StubProvider(food_json())
    result = build_vision_agent(provider, workspace).invoke({"input": vision_input})["result"]
    assert result.error.code == "IMAGE_HASH_MISMATCH"
    assert provider.calls == 0


def test_image_changed_during_model_call_has_no_r01(workspace, vision_input):
    class ChangingProvider(StubProvider):
        def describe(self, image, prompt):
            Image.new("RGB", (12, 12), "red").save(image)
            return super().describe(image, prompt)
    result = build_vision_agent(ChangingProvider(food_json()), workspace).invoke({"input": vision_input})["result"]
    assert result.error is not None
    assert result.error.code == "IMAGE_CHANGED_DURING_INFERENCE"
    assert result.response is None


def test_multiframe_rejected_before_recognition(workspace, vision_input):
    second_image = workspace.root / "second.png"
    Image.new("RGB", (12, 12), "blue").save(second_image)
    request = vision_input["request"]
    request["images"].append({
        "frame_id": "f2", "media_ref": "m2",
        "sha256": hashlib.sha256(second_image.read_bytes()).hexdigest(),
    })
    vision_input["local_images"]["m2"] = second_image

    with pytest.raises(ValidationError) as rejected:
        VisionRequest.model_validate(request)
    assert [(error["loc"], error["type"]) for error in rejected.value.errors()] == [
        (("images",), "too_long"),
    ]

    provider = StubProvider(food_json())
    state = build_vision_agent(provider, workspace).invoke({"input": vision_input})
    result = state["result"]
    assert result.error.code == "INVALID_INPUT"
    assert result.response is None
    assert state["trace"] == ["check_input"]
    assert provider.calls == 0


def test_outside_workspace_rejected(workspace, vision_input):
    vision_input["local_images"]["m1"] = workspace.root.parent / "outside.png"
    provider = StubProvider(food_json())
    result = build_vision_agent(provider, workspace).invoke({"input": vision_input})["result"]
    assert result.error.code == "INVALID_INPUT"
    assert provider.calls == 0


def test_truncated_completion_is_error():
    with pytest.raises(AgentFailure, match="未正常结束"):
        read_completion({"object": "chat.completion", "choices": [{"finish_reason": "length"}]}, datetime.now(UTC))


def test_replay_checks_image_binding(workspace, vision_input):
    image = vision_input["local_images"]["m1"]
    response = workspace.root / "response.json"
    metadata = workspace.root / "metadata.json"
    response.write_text(json.dumps({"object": "chat.completion", "id": "saved1", "model": "test-model",
                                   "choices": [{"finish_reason": "stop", "message": {"content": food_json()}}]}), encoding="utf-8")
    meta = {"input_images": 1, "image": str(image), "image_sha256": "0" * 64,
            "request_id": "saved1", "model": "test-model"}
    metadata.write_text(json.dumps(meta), encoding="utf-8")
    result = build_vision_agent(ReplayProvider(workspace, response, metadata), workspace).invoke({"input": vision_input})["result"]
    assert result.mode == "replay"
    assert result.error.code == "REPLAY_MISMATCH"


def test_cli_uses_argument_array_and_preserves_prompt(workspace, vision_input, monkeypatch):
    """模型提示词不得经过 cmd 解释，保留中文和潜在 shell 特殊字符。"""
    import subprocess
    node = workspace.root / "node.exe"
    script = workspace.root / "bailian.mjs"
    node.touch()
    script.touch()
    launcher = workspace.root / "bl.cmd"
    launcher.write_text(f'"{node}" "%~dp0bailian.mjs" %*\n', encoding="utf-8")
    provider = BailianCLIProvider(workspace)
    monkeypatch.setattr(provider, "_cli_environment", lambda: {})
    def run(args, **kwargs):
        assert isinstance(args, list)
        assert args[0] == str(node)
        assert kwargs.get("shell", False) is False
        assert "食品识别" in args[args.index("--prompt") + 1]
        raw = {"object": "chat.completion", "id": "real-test", "model": "qwen3.8-flash",
               "choices": [{"finish_reason": "stop", "message": {"content": food_json()}}]}
        return subprocess.CompletedProcess(args, 0, json.dumps(raw), "")
    monkeypatch.setattr(subprocess, "run", run)
    result = build_vision_agent(provider, workspace).invoke({"input": vision_input})["result"]
    assert result.error is None


def test_cli_does_not_expose_stderr_secrets(workspace, vision_input, monkeypatch):
    import subprocess
    provider = BailianCLIProvider(workspace)
    monkeypatch.setattr(provider, "_cli_environment", lambda: {})
    monkeypatch.setattr(provider, "_node_command", lambda: (workspace.root / "node.exe", workspace.root / "cli.mjs"))
    provider.launcher.touch()
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "401 secret-test-value"))
    result = build_vision_agent(provider, workspace).invoke({"input": vision_input})["result"]
    assert result.error.code == "AUTH_FAILED"
    assert "secret-test-value" not in result.model_dump_json()


def test_windows_config_loading_with_spaces(workspace):
    """实际执行无凭据的测试 env.cmd，防止 cmd 引号回归。"""
    import os
    if os.name != "nt":
        pytest.skip("Windows CLI 专属")
    from fridge_agents.config import Workspace
    spaced = workspace.root / "project with spaces"
    folder = spaced / ".tools/bailian"
    folder.mkdir(parents=True)
    (folder / "env.cmd").write_text('@set "FRIDGE_TEST_VALUE=ok"\n', encoding="utf-8")
    provider = BailianCLIProvider(Workspace(spaced))
    assert provider._cli_environment()["FRIDGE_TEST_VALUE"] == "ok"


def test_empty_graph_input_is_structured_error(workspace):
    provider = StubProvider(food_json())
    result = build_vision_agent(provider, workspace).invoke({})["result"]
    assert result.error.code == "INVALID_INPUT"
    assert provider.calls == 0


def test_replay_rejects_non_object_metadata(workspace, vision_input):
    response, metadata = workspace.root / "response.json", workspace.root / "metadata.json"
    response.write_text("{}", encoding="utf-8")
    metadata.write_text("[]", encoding="utf-8")
    result = build_vision_agent(ReplayProvider(workspace, response, metadata), workspace).invoke({"input": vision_input})["result"]
    assert result.error.code == "REPLAY_MISMATCH"
