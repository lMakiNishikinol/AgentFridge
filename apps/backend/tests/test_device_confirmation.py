import json
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from app.core.dependencies import current_principal
from app.core.security import Principal
from app.devices.confirmation import fixed_observation
from app.devices.worker import ClaimedEvent, DeviceProcessor, run_once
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
    accepted = client.post(path, json=body, headers=headers)
    assert accepted.status_code == 200
    assert client.post(path, json=body, headers=headers).json()["data"] == accepted.json()["data"]
    assert run_once(database, processor)
    assert not run_once(database, processor)
    assert client.post(path, json=body, headers=headers).json()["data"] == accepted.json()["data"]
    assert len(vision_calls) == 1
    assert analysis_calls == ["番茄", "苹果"]
