"""Same PR71 fixtures through real subgraphs, worker finish and the W05 HTTP route.

Persistence and authentication are substitutes here; no model, W04 upload or real DB.
"""

import json
import os
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.dependencies import current_principal
from app.core.security import utcnow
from app.devices import worker
from app.devices.models import ReceivedEdgeEvent
from app.devices.router import router
from app.devices.service import event_detail
from app.jobs.models import Job

ROOT = Path(__file__).resolve().parents[3]


class Store:
    """Keep the same event/task pair across finish() and the actual W05 handler."""

    def __init__(self, event, job):
        self.event, self.job = event, job

    def __call__(self):
        return self

    def begin(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def connection(self, **kwargs):
        return None

    def get(self, model, identity, **kwargs):
        row = self.job if model is Job else self.event
        assert model in {Job, ReceivedEdgeEvent} and identity == row.id
        return row

    def scalar(self, statement):
        return self.event


def make_rows(case):
    request = case["input"]["request"]
    frame = request["images"][0]
    lease = utcnow() + timedelta(minutes=5)
    manifest = {
        "event_id": request["event_id"],
        "occurred_at": "2026-12-02T00:00:00Z",
        "direction": "in",
        "direction_state": "confirmed",
        "evidence": {"motion_observed": True, "zones": ["outside", "gate", "inside"]},
        "frames": [
            {
                **frame,
                "captured_at": "2026-12-02T00:00:00Z",
                "width": 48,
                "height": 48,
                "media_type": "image/png",
                "byte_size": 515,
            }
        ],
    }
    manifest["frames"][0].pop("media_ref")
    crop = (
        ROOT / "apps/agents/examples" / case["input"]["local_images"][frame["media_ref"]]
    ).read_bytes()
    manifest["frames"][0]["byte_size"] = len(crop)
    manifest["frames"][0]["width"] = int.from_bytes(crop[16:20], "big")
    manifest["frames"][0]["height"] = int.from_bytes(crop[20:24], "big")
    job = SimpleNamespace(
        id=request["task_id"],
        request_id=request["request_id"],
        state="running",
        lease_until=lease,
        attempt=1,
        result=None,
        error=None,
    )
    event = SimpleNamespace(
        id=f"receipt-{case['id']}",
        task_id=job.id,
        event_id=request["event_id"],
        manifest=manifest,
        processing_result=None,
        resolution=None,
    )
    claimed = worker.ClaimedEvent(
        job.id,
        job.request_id,
        event.id,
        event.event_id,
        lease,
        manifest,
        crop,
    )
    return event, job, claimed


@pytest.mark.parametrize("case_id", ["success", "uncertain", "bad_image", "model_failure"])
def test_same_single_image_cases_through_worker_and_w05(case_id, tmp_path, monkeypatch):
    pytest.importorskip(
        "langchain_core", reason="Cross-module checks need the agents test dependencies"
    )
    # Import the reviewed PR71 provider without adding another production adapter.
    import importlib.util

    from fridge_agents.analysis.graph import build_analysis_agent
    from fridge_agents.analysis.schemas import Catalog
    from fridge_agents.analysis.tools import build_catalog_tools
    from fridge_agents.config import Workspace
    from langchain_core.runnables import RunnableLambda

    spec = importlib.util.spec_from_file_location(
        "single_image_fixture", ROOT / "apps/agents/scripts/check_single_image_vision.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    cases = json.loads(
        (ROOT / "apps/agents/examples/single_image_vision/cases.json").read_text(encoding="utf-8")
    )
    case = next(value for value in cases if value["id"] == case_id)
    event, job, claimed = make_rows(case)
    store = Store(event, job)
    provider = module.FixtureProvider(case_id, case["provider"])
    catalog = Catalog.model_validate_json(
        (ROOT / "apps/agents/data/catalog.json").read_text(encoding="utf-8")
    )
    analysis = build_analysis_agent(build_catalog_tools(catalog))
    analysis_calls = []

    def analyze(state):
        analysis_calls.append(state)
        return analysis.invoke(state)

    processor = worker.DeviceProcessor.__new__(worker.DeviceProcessor)
    processor.provider = provider
    processor.workspace = Workspace(tmp_path)
    processor.stage = tmp_path
    processor.analysis = RunnableLambda(analyze)
    monkeypatch.setattr(worker, "claim", lambda sessions: claimed)
    assert worker.run_once(store, processor)

    app = FastAPI()
    app.state.session_factory = store
    app.include_router(router)
    app.dependency_overrides[current_principal] = lambda: SimpleNamespace(household_id="home-test")

    @app.middleware("http")
    async def request_identity(request, call_next):
        request.state.request_id = f"query-{case_id}"
        return await call_next(request)

    with TestClient(app) as client:
        response = client.get(f"/api/v1/food-events/{event.event_id}")
    assert response.status_code == 200, response.text
    envelope = response.json()
    public = envelope["data"]
    assert envelope["ok"] is True and envelope["error"] is None
    assert public["event_id"] == event.event_id
    assert public["task_id"] == job.id and public["task_state"] == job.state
    assert public["inference_run_id"] == event.id
    assert provider.calls == case["expected"]["provider_calls"]
    assert len(analysis_calls) == (1 if case_id == "success" else 0)
    if case_id in {"bad_image", "model_failure"}:
        assert public["state"] == job.state == "failed"
        assert public["error"]["code"] == job.error["code"] == case["expected"]["error_code"]
        assert public["questions"] == []
    else:
        assert public["state"] == job.state == "waiting_user" and public["error"] is None
        assert public["questions"]
    if case_id == "uncertain":
        assert {
            "field": "items.0.reshoot_hint",
            "question": "拍摄罐身全貌及正面标签。",
            "choices": [],
        } in public["questions"]
    if case_id == "success":
        assert public["items"][0]["name"] == "番茄"
        assert event.processing_result["analysis_result"]["status"] == "needs_input"
    directory = os.environ.get("AF_DEVICE_CASE_REPORT_DIR")
    if directory:
        target = Path(directory)
        target.mkdir(parents=True, exist_ok=True)
        report = {
            "case": case_id,
            "mode": "offline_fixture_with_persistence_substitute",
            "provider_calls": provider.calls,
            "analysis_calls": len(analysis_calls),
            "task": {
                "task_id": job.id,
                "state": job.state,
                "error_code": job.error["code"] if job.error else None,
            },
            "w05": envelope,
        }
        (target / f"{case_id}.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )


def sample_rows():
    case = json.loads(
        (ROOT / "apps/agents/examples/single_image_vision/cases.json").read_text(encoding="utf-8")
    )[0]
    return make_rows(case)[:2]


def test_failure_does_not_expose_provider_message_or_diagnostics():
    event, job = sample_rows()
    job.state = "failed"
    job.error = {
        "code": "MODEL_TIMEOUT",
        "message": "PRIVATE_RESPONSE_AND_TOKEN",
        "details": {"raw": "PRIVATE_DIAGNOSTICS"},
    }
    event.processing_result = {"model_diagnostics": {"raw": "PRIVATE_DIAGNOSTICS"}}
    public = event_detail(event, job).model_dump_json()
    assert "MODEL_TIMEOUT" in public
    assert "PRIVATE" not in public and "diagnostics" not in public


@pytest.mark.parametrize("state,expected", [("queued", "queued"), ("running", "recognizing")])
def test_pending_states_have_no_confirmation_questions(state, expected):
    event, job = sample_rows()
    job.state = state
    job.attempt = 0 if state == "queued" else 1
    public = event_detail(event, job)
    assert public.state == expected and public.questions == [] and public.error is None


def test_resolved_event_dominates_late_job_failure():
    event, job = sample_rows()
    event.resolution = {
        "event_id": event.event_id,
        "event_version": 1,
        "state": "resolved",
        "direction": "in",
        "questions": [],
        "items": [],
        "inference_run_id": event.id,
        "resolution_source": "manual",
    }
    job.state = "failed"
    job.error = {"code": "MODEL_TIMEOUT", "message": "late"}
    public = event_detail(event, job)
    assert public.state == "resolved" and public.error is None and public.questions == []


def test_missing_task_and_unknown_errors_fail_closed():
    event, job = sample_rows()
    assert event_detail(event, None).state == "failed"
    job.state = "failed"
    job.error = {"code": "PRIVATE_UNKNOWN_ERROR", "message": "private"}
    public = event_detail(event, job)
    assert public.error.code == "DEVICE_PROCESSING_FAILED" and public.questions == []


@pytest.mark.parametrize(
    "field,value",
    [
        ("event_id", "other-event"),
        ("inference_run_id", "old-run"),
        ("observed_event_version", 1),
    ],
)
def test_reshoot_hint_must_belong_to_current_observation(field, value):
    event, job = sample_rows()
    job.state = "waiting_user"
    observation = {
        "event_id": event.event_id,
        "inference_run_id": event.id,
        "observed_event_version": 0,
        "items": [],
    }
    observation[field] = value
    event.processing_result = {
        "vision_result": {
            "response": observation,
            "foods": [{"reshoot_hint": "other observation hint"}],
        }
    }
    questions = event_detail(event, job).questions
    assert all("reshoot_hint" not in question.field for question in questions)
