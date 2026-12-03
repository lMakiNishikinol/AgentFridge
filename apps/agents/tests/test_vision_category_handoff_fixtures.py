"""验证设备子图消费离线 R01 时的两个反例。"""

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[3]
EXAMPLES = ROOT / "apps/agents/examples"


@pytest.fixture(scope="module")
def cases():
    execution = subprocess.run(
        [sys.executable, "-B", str(ROOT / "apps/agents/scripts/check_vision_category_handoff.py")],
        cwd=ROOT, capture_output=True, encoding="utf-8", timeout=60,
    )
    assert execution.returncode == 0, execution.stderr or execution.stdout
    report = json.loads(execution.stdout)
    assert report["response_source"] == "fixed_fixture"
    assert report["analysis_provider"] == "fixture"
    assert report["real_model_called"] is False
    assert report["confirmation_path_executed"] is False
    cases = {row["id"]: row for row in report["cases"]}
    assert set(cases) == {"food", "explicit_non_food", "uncertain_content", "multiple_foods",
                          "empty_result_counterexample"}
    assert len(report["cases"]) == len(cases)
    for row in cases.values():
        assert row["passed"]
        assert sha256((EXAMPLES / row["image"]).read_bytes()).hexdigest() == row["image_sha256"]
    return cases


def test_report_matches_expected_output(cases):
    expected_path = EXAMPLES / "vision_category_handoff/expected-output.json"
    expected = json.loads(expected_path.read_text(encoding="utf-8"))
    actual = {}
    for name, case in cases.items():
        response = case["vision_result"]["response"]
        actual[name] = {
            "r01": {field: response[field] for field in ("state", "items", "missing_fields")},
            "device_outcome": case["device_outcome"],
            "analysis_food_names": [request["food_name"] for request in case["analysis_requests"]],
        }
    assert actual == expected


def test_empty_result_cannot_establish_non_food(cases):
    food, empty = cases["food"], cases["empty_result_counterexample"]
    known_non_food = cases["explicit_non_food"]
    assert empty["image_sha256"] == food["image_sha256"]
    assert empty["fixture_annotation"]["visible_objects"] == ["番茄"]
    assert known_non_food["fixture_annotation"]["visible_objects"] == ["钥匙"]
    assert known_non_food["fixture_annotation"]["kind"] == "explicit_non_food"
    for case in (empty, known_non_food):
        assert case["fixed_foods"] == []
        result = case["vision_result"]
        assert result["error"] is None
        assert result["response"]["state"] == "no_food_evidence"
        assert result["response"]["items"] == result["foods"] == []
        assert case["device_outcome"]["state"] == "waiting_user"
        assert case["analysis_requests"] == []


def test_single_food_reaches_analysis_and_uncertain_content_waits(cases):
    food, uncertain = cases["food"], cases["uncertain_content"]
    request, = food["analysis_requests"]
    assert request["food_name"] == "番茄"
    assert request["weight_g"] is None
    result = uncertain["vision_result"]
    assert result["response"]["state"] == "needs_input"
    item, = result["response"]["items"]
    assert item["name"] is None and item["quantity"] is None
    assert result["foods"][0]["alternatives"] == ["可乐", "其他罐装饮料"]
    assert result["foods"][0]["reshoot_hint"]
    assert uncertain["analysis_requests"] == []


def test_multiple_identified_foods_wait_for_list_confirmation(cases):
    case = cases["multiple_foods"]
    observation = case["vision_result"]["response"]
    binding = case["handoff_example"]
    assert observation["state"] == "identified"
    assert [item["name"] for item in observation["items"]] == ["番茄", "苹果"]
    assert binding["kind"] == "expected_flow_only"
    assert binding["observed_items"] == [
        {"food_index": index, "name": item["name"]} for index, item in enumerate(observation["items"])
    ]
    for key in ("event_id", "observed_event_version", "inference_run_id"):
        assert binding[key] == observation[key]
    assert case["device_outcome"]["state"] == "waiting_user"
    assert "food_identity" in case["device_outcome"]["missing_fields"]
    assert binding["before_confirmation"]["confirmed_food_indices"] is None
    assert case["analysis_requests"] == binding["before_confirmation"]["analysis_requests"] == []
    assert binding["after_confirmation_example"]["confirmed_food_indices"] == [0, 1]
