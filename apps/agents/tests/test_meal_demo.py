import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fridge_agents.planning.meal_demo import run_fixture

FIXTURE = (
    Path(__file__).parents[1] / "src/fridge_agents/planning/meal_examples.fixture.json"
)


@pytest.mark.parametrize(
    "scenario,web,passed",
    [
        ("new", None, None),
        ("reheat", "ok", True),
        ("remix", "ok", True),
        ("leftover-rejected", None, None),
        ("missing-history", None, None),
        ("web-partial", "partial", True),
        ("review-rejected", "ok", False),
        ("no-reference-experiment", "disabled", True),
    ],
)
def test_offline_demo_reports_actual_scope(scenario, web, passed):
    report = run_fixture(FIXTURE, scenario)
    assert report["external_requests"] == 0
    assert report["real_model_called"] is False and report["database_written"] is False
    assert (
        report["real_B_assessment"] is False
        and report["real_preparation_check"] is False
    )
    assert (report["result"]["web"] or {}).get("status") == web
    assert (report["review"] or {}).get("passed") == passed
    if scenario == "new":
        assert report["result"]["conventional"]["proposal"]
    elif scenario in {"leftover-rejected", "missing-history"}:
        assert (
            not report["result"]["extension"]["candidates"]
            and report["fixed_model_calls"] == 0
        )
    else:
        assert report["result"]["extension"]["public_payload_ready"] is False


def test_cli_runs_outside_repository(tmp_path):
    run = subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "fridge_agents.planning.meal_demo",
            "--scenario",
            "remix",
        ],
        cwd=tmp_path,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        env={**os.environ, "PYTHONUTF8": "1"},
    )
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout)["review"]["passed"] is True
