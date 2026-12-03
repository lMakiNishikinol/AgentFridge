"""通过命令行复跑仓库内样例，并检查固定响应实际收到的帧。"""

from hashlib import sha256
import json
from pathlib import Path
from shutil import copytree
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "apps/agents/scripts/demo_auxiliary_vision.py"
SAMPLE = ROOT / "apps/agents/examples/auxiliary_vision"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def run_demo(*args):
    return subprocess.run([sys.executable, "-B", str(SCRIPT), *map(str, args)],
                          cwd=ROOT, capture_output=True, encoding="utf-8", timeout=60)


@pytest.fixture(scope="module")
def report():
    result = run_demo()
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["unexpected_cases"] == []
    assert report["fixture_origin"] == "synthetic"
    return report["cases"]


def test_tracked_examples_and_image_digests(report):
    for name in ("primary_only", "primary_with_auxiliary", "conflicting_identity"):
        assert report[name] == read_json(SAMPLE / f"example-{name}.json")
    single = report["primary_only"]
    pair = report["primary_with_auxiliary"]
    assert single["input"]["event_binding"] == pair["input"]["event_binding"]
    for case, frames, cited, name in (
        (single, [100], ["demo-crop-100"], None),
        (pair, [100, 110], ["demo-aux-110"], "可乐"),
    ):
        images = case["input"]["images"]
        assert [image["frame_number"] for image in images] == frames
        assert len({(image["event_id"], image["object_id"]) for image in images}) == 1
        for image in images:
            path = SAMPLE / image["path"]
            assert not Path(image["path"]).is_absolute()
            assert sha256(path.read_bytes()).hexdigest() == image["sha256"]
        output = case["output"]
        food, = output["foods"]
        assert food["observation"]["standard_name"] == name
        assert food["observation"]["count"] is None and food["quantity"] is None and food["unit"] is None
        assert food["evidence_frame_ids"] == output["fixed_call"]["evidence_frame_ids"] == cited
        assert output["fixed_call"]["received_frame_ids"] == [image["frame_id"] for image in images]
        assert output["response_source"] == "fixed_fixture"
        assert not output["real_model_called"] and not output["backend_acceptance_verified"]
        assert not output["inventory_applied"]
    assert single["output"]["r01_test_output"]["items"][0]["evidence_frame_ids"] == ["demo-crop-100"]
    assert pair["output"]["r01_test_output"] is None
    source = read_json(SAMPLE / "packet/source.json")
    assert sha256((SAMPLE / "primary-source.png").read_bytes()).hexdigest() == source["source_sha256"]


@pytest.mark.parametrize("reason", [
    "auxiliary_missing", "auxiliary_digest_mismatch", "event_mismatch",
    "conflicting_identity", "association_gap",
])
def test_control_rejects_auxiliary_before_fixed_response(report, reason):
    case = report[reason]
    output = case["output"]
    assert output["auxiliary_rejection"] == reason
    assert output["fixed_call"]["received_frame_ids"] == ["demo-crop-100"]
    assert output["r01_test_output"] == report["primary_only"]["output"]["r01_test_output"]
    assert output["foods"] == report["primary_only"]["output"]["foods"]
    if reason == "conflicting_identity":
        candidate = case["input"]["auxiliary_proposal"]
        primary, = case["input"]["images"]
        assert candidate["track_id"] == primary["track_id"]
        assert candidate["object_id"] != primary["object_id"]


@pytest.mark.parametrize(("fault", "reason"), [
    ("removed", "auxiliary_missing"), ("replaced", "auxiliary_digest_mismatch"),
])
def test_real_media_failure_preserves_primary_fallback(tmp_path, fault, reason):
    sample = tmp_path / "fixture"
    copytree(SAMPLE, sample)
    auxiliary = sample / "auxiliary.png"
    if fault == "removed":
        auxiliary.unlink()
    else:
        auxiliary.write_bytes((sample / "swap.png").read_bytes())
    output = tmp_path / "result.json"
    result = run_demo("--sample-dir", sample, "--output", output)
    assert result.returncode == 1, result.stderr
    report = read_json(output)
    assert "primary_with_auxiliary" in report["unexpected_cases"]
    case = report["cases"]["primary_with_auxiliary"]
    assert case["output"]["auxiliary_rejection"] == reason
    assert case["output"]["fixed_call"]["received_frame_ids"] == ["demo-crop-100"]
    assert case["output"]["r01_test_output"]["event_id"] == "demo-event-cola"


def test_broken_primary_packet_has_no_report(tmp_path):
    sample = tmp_path / "fixture"
    copytree(SAMPLE, sample)
    (sample / "packet/demo-crop-100.png").write_bytes((sample / "swap.png").read_bytes())
    output = tmp_path / "invalid.json"
    result = run_demo("--sample-dir", sample, "--output", output)
    assert result.returncode == 1
    assert "EDGE_PACKET_INTEGRITY_FAILED" in result.stderr
    assert not output.exists()
