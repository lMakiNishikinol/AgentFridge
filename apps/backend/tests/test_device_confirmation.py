import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from app.core.dependencies import current_principal
from app.core.security import Principal
from app.devices.confirmation import fixed_observation
from app.devices.dispatch_receipts import RECEIPTS, DispatchBlocked, dispatch_confirmed_item
from app.devices.models import ReceivedEdgeEvent
from app.devices.worker import ClaimedEvent, DeviceProcessor, claim, run_once
from app.inventory.models import FoodLot
from app.jobs.models import Job
from tests.test_device_intake import device as device
from tests.test_device_intake import event_parts, post


def test_food_list_http_rejects_missing_user_session(unit_client):
    path = "/api/v1/food-events/event_a/food-list-confirmation"
    assert unit_client.get(path).status_code == 401
    assert unit_client.post(path, json={}).status_code == 401


def test_food_list_http_checks_csrf_before_queueing(unit_client, monkeypatch):
    from app.devices import router

    def unexpected(*_args):
        pytest.fail("unauthorized request reached the queue")

    monkeypatch.setattr(router, "queue_food_list", unexpected)
    unit_client.app.dependency_overrides[current_principal] = lambda: Principal(
        user_id="user",
        household_id="house",
        session_id="session",
        csrf_token="expected",
        expires_at=datetime.now(UTC),
    )
    headers = {"Origin": "http://localhost:5173", "X-CSRF-Token": "wrong", "Idempotency-Key": "one"}
    path = "/api/v1/food-events/event_a/food-list-confirmation"
    assert unit_client.post(path, json={}, headers=headers).status_code == 403


@pytest.fixture
def pipeline(tmp_path):
    from fridge_agents.analysis.schemas import AnalysisResult
    from fridge_agents.config import Workspace
    from fridge_agents.vision.providers import ProviderReply
    from langchain_core.runnables import RunnableLambda

    manifest, _, crop = event_parts("event_a")
    event = ClaimedEvent(
        "task-a", "request-a", "receipt-a", "event_a", datetime.now(UTC), manifest, crop
    )
    vision_calls, analysis_calls = [], []
    item = {
        "food_name": "番茄",
        "category": "蔬菜",
        "count": 1,
        "status": "identified",
        "alternatives": [],
        "reason": "测试样例",
    }

    def describe(image, _prompt):
        vision_calls.append(image)
        data = {"foods": processor.provider.foods}
        return ProviderReply(json.dumps(data, ensure_ascii=False), "test", "v1", datetime.now(UTC))

    def analyze(state):
        request = state["input"]
        analysis_calls.append(request.food_name)
        return {
            "result": AnalysisResult(
                request_id=request.request_id,
                food_name=request.food_name,
                mode="fixture",
                status="needs_input",
                missing_fields=["weight_g"],
            )
        }

    processor = DeviceProcessor.__new__(DeviceProcessor)
    processor.workspace = Workspace(tmp_path)
    processor.stage = tmp_path
    processor.provider = SimpleNamespace(
        mode="test",
        describe=describe,
        foods=[item, {**item, "food_name": "苹果", "category": "水果"}],
    )
    processor.analysis = RunnableLambda(analyze)
    return processor, event, vision_calls, analysis_calls


def ready_resume(pipeline):
    processor, event, vision_calls, analysis_calls = pipeline
    initial = processor.process(event)
    assert initial["vision_handoff_state"] == "waiting_food_list_confirmation"
    assert len(vision_calls) == 1
    assert analysis_calls == []
    binding = fixed_observation(event.receipt_id, event.event_id, initial["vision_result"])
    initial["food_list_confirmation"] = {"binding": binding.model_dump(), "food_indices": [1, 0]}
    return replace(event, resume=True, prior=initial, authorized=True)


def test_confirmed_list_dispatches_in_observation_order(pipeline):
    event = ready_resume(pipeline)
    processor, _, vision_calls, analysis_calls = pipeline
    outcome = processor.process(event)
    assert len(vision_calls) == 1
    assert analysis_calls == ["番茄", "苹果"]
    assert [row["food_index"] for row in outcome["food_analysis_results"]] == [0, 1]
    assert all(
        row["result"] is not None and row["error"] is None
        for row in outcome["food_analysis_results"]
    )
    assert outcome["outcome"]["state"] == "waiting_user"
    assert outcome["outcome"]["missing_fields"] == ["items.0.weight_g", "items.1.weight_g"]


def test_resume_with_real_analysis_graph_without_reloading_photo(pipeline):
    from fridge_agents.analysis.graph import build_analysis_agent
    from fridge_agents.analysis.schemas import Catalog
    from fridge_agents.analysis.tools import build_catalog_tools

    processor, _, vision_calls, _ = pipeline
    event = ready_resume(pipeline)
    assert event.prior["vision_request"]["request_id"] == event.request_id
    assert event.prior["observation_binding"] == event.prior["food_list_confirmation"]["binding"]
    fixture = Path(__file__).resolve().parents[2] / "agents/examples/catalog.fixture.json"
    processor.analysis = build_analysis_agent(
        build_catalog_tools(Catalog.model_validate_json(fixture.read_text(encoding="utf-8")))
    )
    result = processor.process(replace(event, crop=b""))
    assert len(vision_calls) == 1
    assert [(row["food_index"], row["request_id"]) for row in result["food_analysis_results"]] == [
        (0, "request-a-food-0"),
        (1, "request-a-food-1"),
    ]
    assert all(row["result"]["status"] == "needs_input" for row in result["food_analysis_results"])


@pytest.mark.parametrize("changed_field", ["request_id", "task_id", "image_sha256", "observation"])
def test_fixed_request_cannot_drift_between_initial_and_resume(pipeline, changed_field):
    event = ready_resume(pipeline)
    processor, _, vision_calls, analysis_calls = pipeline
    if changed_field == "image_sha256":
        event.manifest["frames"][0]["sha256"] = "0" * 64
    elif changed_field == "observation":
        event.prior["vision_result"]["response"]["provider_version"] = "changed"
    else:
        event = replace(event, **{changed_field: "different"})
    with pytest.raises(ValueError):
        processor.process(event)
    assert len(vision_calls) == 1
    assert analysis_calls == []


def test_older_receipt_recovers_request_from_job_and_manifest(pipeline):
    event = ready_resume(pipeline)
    del event.prior["vision_request"]
    del event.prior["observation_binding"]
    processor, _, vision_calls, analysis_calls = pipeline
    processor.process(replace(event, crop=b""))
    assert len(vision_calls) == 1
    assert analysis_calls == ["番茄", "苹果"]


def test_failed_item_keeps_other_result_and_reports_failure(pipeline):
    from langchain_core.runnables import RunnableLambda

    processor, _, _, _ = pipeline
    event = ready_resume(pipeline)
    analyze = processor.analysis

    def fail_first(value):
        if value["input"].request_id.endswith("-food-0"):
            raise RuntimeError("analysis failed for first item")
        return analyze.invoke(value)

    processor.analysis = RunnableLambda(fail_first)
    outcome = processor.process(event)
    first, second = outcome["food_analysis_results"]
    assert first["error"]["code"] == "FOOD_ANALYSIS_FAILED"
    assert second["result"]["food_name"] == "苹果"
    assert outcome["outcome"]["state"] == "failed"


def test_same_name_keeps_separate_indices_and_request_ids(pipeline):
    processor, _, _, analysis_calls = pipeline
    processor.provider.foods[1] = dict(processor.provider.foods[0])
    outcome = processor.process(ready_resume(pipeline))
    assert analysis_calls == ["番茄", "番茄"]
    rows = outcome["food_analysis_results"]
    assert [row["food_index"] for row in rows] == [0, 1]
    assert len({row["request_id"] for row in rows}) == 2


def test_uncertain_item_retains_candidates_and_blocks_analysis(pipeline):
    processor, _, _, analysis_calls = pipeline
    processor.provider.foods[1].update(
        food_name="不确定",
        category="不确定",
        status="uncertain",
        count=None,
        alternatives=["苹果", "梨"],
        reshoot_hint="请拍正面",
    )
    outcome = processor.process(ready_resume(pipeline))
    assert outcome["vision_handoff_state"] == "uncertain"
    assert outcome["vision_result"]["foods"][1]["alternatives"] == ["苹果", "梨"]
    assert analysis_calls == []


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("event_id", "other-event"),
        ("inference_run_id", "other-run"),
        ("observation_ref", "other-ref"),
        ("observed_event_version", 1),
        ("observation_version", 1),
        ("observation_sha256", "0" * 64),
        ("food_indices", [0, 2]),
        ("food_indices", [0, 0]),
        ("authorized", False),
    ],
)
def test_invalid_confirmation_never_dispatches(pipeline, field, value):
    event = ready_resume(pipeline)
    processor, _, vision_calls, analysis_calls = pipeline
    if field == "authorized":
        event = replace(event, authorized=value)
    else:
        confirmation = event.prior["food_list_confirmation"]
        target = confirmation if field == "food_indices" else confirmation["binding"]
        target[field] = value
    with pytest.raises(ValueError):
        processor.process(event)
    assert len(vision_calls) == 1
    assert analysis_calls == []


@pytest.mark.postgres
@pytest.mark.usefixtures("device")
def test_confirmed_food_list_replay_keeps_one_dispatch(logged_in, database, pipeline):
    client, session = logged_in
    processor, _, vision_calls, analysis_calls = pipeline
    assert post(client, "event_a").status_code == 202
    assert run_once(database, processor)
    assert not run_once(database, processor)
    assert analysis_calls == []
    path = "/api/v1/food-events/event_a/food-list-confirmation"
    pending = client.get(path)
    assert pending.status_code == 200
    body = {"binding": pending.json()["data"]["binding"], "food_indices": [1, 0]}
    headers = {
        "Origin": "http://localhost:5173",
        "X-CSRF-Token": session["csrf_token"],
        "Idempotency-Key": "food-list-1",
    }
    assert (
        client.post(path, json=body, headers={**headers, "X-CSRF-Token": "invalid"}).status_code
        == 403
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(client.post, path, json=body, headers=headers) for _ in range(2)]
        concurrent = [future.result() for future in futures]
    accepted = concurrent[0]
    assert all(response.status_code == 200 for response in concurrent)
    assert concurrent[1].json()["data"] == accepted.json()["data"]
    assert (
        client.post(path, json={**body, "food_indices": [0, 1]}, headers=headers).status_code == 409
    )
    assert client.post(path, json=body, headers=headers).json()["data"] == accepted.json()["data"]
    assert run_once(database, processor)
    assert not run_once(database, processor)
    assert client.post(path, json=body, headers=headers).json()["data"] == accepted.json()["data"]
    assert len(vision_calls) == 1
    assert analysis_calls == ["番茄", "苹果"]
    event_path = "/api/v1/food-events/event_a"
    fetch = client.get(event_path).json()["data"]
    assert any(question["field"] == "items.0.weight_g" for question in fetch["questions"])
    inventory_attempt = {
        "expected_event_version": 0,
        "direction": "in",
        "items": [{"lot_id": None, "name": "苹果", "quantity": "1", "unit": "piece"}],
    }
    assert (
        client.post(
            event_path + "/resolve",
            json=inventory_attempt,
            headers={**headers, "Idempotency-Key": "inventory-1"},
        ).status_code
        == 409
    )
    with database() as db:
        stored = db.scalar(select(ReceivedEdgeEvent)).processing_result
        assert [stored[RECEIPTS][str(index)]["state"] for index in range(2)] == ["completed"] * 2
        assert db.scalar(select(func.count()).select_from(FoodLot)) == 0


@pytest.mark.postgres
@pytest.mark.usefixtures("device")
def test_expired_lease_leaves_completed_item_on_disk(logged_in, database, pipeline):
    client, session = logged_in
    processor, _, vision_calls, analysis_calls = pipeline
    assert post(client, "event_a").status_code == 202
    assert run_once(database, processor)
    path = "/api/v1/food-events/event_a/food-list-confirmation"
    binding = client.get(path).json()["data"]["binding"]
    accepted = client.post(
        path,
        json={"binding": binding, "food_indices": [0, 1]},
        headers={
            "Origin": "http://localhost:5173",
            "X-CSRF-Token": session["csrf_token"],
            "Idempotency-Key": "food-list-interrupt",
        },
    )
    assert accepted.status_code == 200
    event = claim(database)

    def expire_before_second(food_index, request_id, invoke):
        if food_index == 1:
            with database.begin() as db:
                job = db.get(Job, event.task_id, with_for_update=True)
                job.lease_until = datetime.now(UTC) - timedelta(seconds=1)
        return dispatch_confirmed_item(database, event, food_index, request_id, invoke)

    with pytest.raises(DispatchBlocked):
        processor.process(event, dispatch=expire_before_second)
    assert claim(database) is None
    assert len(vision_calls) == 1
    assert analysis_calls == ["番茄"]
    with database() as db:
        result = db.get(ReceivedEdgeEvent, event.receipt_id).processing_result
        assert set(result[RECEIPTS]) == {"0"}
        assert result[RECEIPTS]["0"]["state"] == "completed"
        job = db.get(Job, event.task_id)
        assert job.error["code"] == "FOOD_LIST_ANALYSIS_INTERRUPTED"
        assert job.result is None
