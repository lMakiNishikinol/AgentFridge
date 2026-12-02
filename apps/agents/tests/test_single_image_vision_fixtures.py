"""联验样例经过正式单图入口，结果可直接交给调用方核对。"""

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[3]
EXAMPLES = ROOT / "apps/agents/examples"


def test_offline_single_image_fixtures():
    run = subprocess.run(
        [sys.executable, "-B", str(ROOT / "apps/agents/scripts/check_single_image_vision.py")],
        cwd=ROOT, capture_output=True, encoding="utf-8", timeout=60,
    )
    assert run.returncode == 0, run.stderr or run.stdout
    report = json.loads(run.stdout)
    assert report["mode"] == "offline_fixture"
    assert not report["real_model_called"]
    assert not report["backend_acceptance_verified"]
    assert not report["inventory_applied"]
    cases = {case["id"]: case for case in report["cases"]}
    assert len(report["cases"]) == len(cases) == 4
    assert set(cases) == {"success", "uncertain", "bad_image", "model_failure"}
    expected_path = EXAMPLES / "single_image_vision/expected-output.json"
    expected = json.loads(expected_path.read_text(encoding="utf-8"))
    assert set(expected) == set(cases)
    for case in cases.values():
        assert case["passed"]
        assert expected[case["id"]] == {
            "provider_calls": case["actual"]["provider_calls"], "trace": case["trace"],
            **{key: case["result"][key] for key in ("response", "foods", "error")},
        }
        request = case["input"]["request"]
        frame, = request["images"]
        relative = case["input"]["local_images"][frame["media_ref"]]
        assert sha256((EXAMPLES / relative).read_bytes()).hexdigest() == frame["sha256"]
        response = case["result"]["response"]
        if response:
            for field in ("event_id", "observed_event_version", "inference_run_id"):
                assert response[field] == request[field]
            assert response["items"][0]["evidence_frame_ids"] == [frame["frame_id"]]

    good = cases["success"]["result"]
    assert good["response"]["state"] == "identified"
    assert good["foods"][0]["raw_model_name"] == "西红柿"
    assert good["foods"][0]["standard_name"] == "番茄"
    item, = good["response"]["items"]
    assert (item["name"], item["quantity"], item["unit"]) == ("番茄", "1", "piece")

    uncertain = cases["uncertain"]["result"]
    assert uncertain["response"]["state"] == "needs_input"
    assert uncertain["foods"][0]["alternatives"] == ["可乐", "其他罐装饮料"]
    item, = uncertain["response"]["items"]
    assert item["name"] is item["quantity"] is item["unit"] is None
    assert {"name", "category", "quantity"} <= set(item["information_gaps"])

    for name, error, calls, trace in (
        ("bad_image", "INVALID_INPUT", 0, ["check_input"]),
        ("model_failure", "MODEL_TIMEOUT", 1, ["check_input", "recognize_and_validate"]),
    ):
        case = cases[name]
        assert case["actual"]["provider_calls"] == calls
        assert case["trace"] == trace
        assert case["result"]["error"]["code"] == error
        assert case["result"]["response"] is None and case["result"]["foods"] == []
