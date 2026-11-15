"""独立操作脚本的用户路径；可解码 PNG、实际 edge 校验及离线重放。"""

import hashlib
import json
import os
from pathlib import Path
import runpy

import pytest
from test_vision_edge_adapter import packet
from test_vision import food_json


@pytest.fixture
def operation(packet):
    root, options = packet
    workspace = options["workspace"].root
    binding, refs = workspace / "binding.json", workspace / "refs.json"
    binding.write_text(json.dumps(options["binding"]), encoding="utf-8")
    refs.write_text(json.dumps(options["media_refs"]), encoding="utf-8")
    args = ["--workspace", str(workspace), "--packet-dir", str(root), "--binding", str(binding),
            "--media-refs", str(refs), "--crop-frame-id", "crop", "--edge-contract", os.environ["AGENTFRIDGE_EDGE_CONTRACT"]]
    # 实际校验器在外部只读checkout；用户工作区应包含两个checkout。
    args[1] = "F:/smart_yolo"
    main = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/run_edge_vision.py"))["main"]
    return root, workspace, args, main


def test_script_validate_only_and_no_overwrite(operation):
    root, work, args, main = operation
    output = work / "validate-result"
    before = {path.name: path.read_bytes() for path in root.iterdir()}
    assert main([*args, "--output-dir", str(output)]) == 0
    report = json.loads((output / "result.json").read_text(encoding="utf-8"))
    assert report["status"] == "validated_only"
    assert report["real_model_called"] is False
    assert report["backend_acceptance_verified"] is False and report["inventory_applied"] is False
    assert json.loads((output / "observation.json").read_text(encoding="utf-8")) is None
    assert json.loads((output / "sidecar.json").read_text(encoding="utf-8"))["source"]["origin_frame_id"] == "origin"
    assert {path.name: path.read_bytes() for path in root.iterdir()} == before
    saved = (output / "result.json").read_bytes()
    assert main([*args, "--output-dir", str(output)]) == 2
    assert (output / "result.json").read_bytes() == saved


@pytest.mark.parametrize("fault", ["missing", "digest", "binding", "mapping", "outside", "inside_packet", "replay_pair"])
def test_script_failures_never_leave_success_marker(operation, fault):
    root, work, args, main = operation
    output = work / "failure-result"
    if fault == "missing":
        (root / "crop.png").unlink()
    elif fault == "digest":
        (root / "origin.png").write_bytes(b"bad")
    elif fault == "binding":
        path = work / "binding.json"
        data = json.loads(path.read_text()); data["event_id"] = "wrong"
        path.write_text(json.dumps(data))
    elif fault == "mapping":
        (work / "refs.json").write_text("{}")
    elif fault == "outside":
        output = Path("D:/not-allowed-edge-output")
    elif fault == "inside_packet":
        output = root / "result"
    else:
        args += ["--replay-response", str(work / "missing.json")]
    assert main([*args, "--output-dir", str(output)]) != 0
    if fault in {"outside", "inside_packet"}:
        assert not output.exists()
    else:
        report = json.loads((output / "result.json").read_text(encoding="utf-8"))
        assert report["status"] == "failed" and report["error"]["code"]
        assert report["backend_acceptance_verified"] is False and report["inventory_applied"] is False
        assert json.loads((output / "r01.json").read_text(encoding="utf-8")) is None


@pytest.mark.parametrize("tampered", [False, True])
def test_script_replays_saved_response_without_new_model(operation, tampered):
    root, work, args, main = operation
    response, metadata = work / "response.json", work / "replay.json"
    response.write_text(json.dumps({"object": "chat.completion", "id": "saved-test", "model": "test-model",
        "choices": [{"finish_reason": "stop", "message": {"content": food_json()}}]}), encoding="utf-8")
    metadata.write_text(json.dumps({"input_images": 1, "image": str(root / "crop.png"),
        "image_sha256": "0" * 64 if tampered else hashlib.sha256((root / "crop.png").read_bytes()).hexdigest(),
        "request_id": "saved-test", "model": "test-model"}), encoding="utf-8")
    output = work / "replay-output"
    assert main([*args, "--replay-response", str(response), "--replay-metadata", str(metadata),
                 "--output-dir", str(output)]) == (1 if tampered else 0)
    report = json.loads((output / "result.json").read_text(encoding="utf-8"))
    assert report["status"] == ("failed" if tampered else "replay_succeeded")
    assert report["backend_acceptance_verified"] is False and report["inventory_applied"] is False
    observed = json.loads((output / "observation.json").read_text(encoding="utf-8"))
    assert observed["mode"] == "replay"
    if not tampered:
        assert observed["provenance"]["prompt_applied"] is False
        assert json.loads((output / "r01.json").read_text(encoding="utf-8"))["event_id"] == "edge_event"
