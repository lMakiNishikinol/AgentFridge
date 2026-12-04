from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from app.devices import dispatch_receipts
from app.devices.confirmation import fixed_observation
from app.devices.dispatch_receipts import RECEIPTS, DispatchBlocked, dispatch_confirmed_item
from app.devices.models import ReceivedEdgeEvent
from app.jobs.models import Job


@pytest.fixture
def dispatch_fixture(monkeypatch):
    vision = {
        "response": {
            "event_id": "event-a",
            "observed_event_version": 0,
            "inference_run_id": "receipt-a",
            "items": [{}, {}],
        }
    }
    binding = fixed_observation("receipt-a", "event-a", vision).model_dump()
    prior = {
        "vision_result": vision,
        "vision_handoff_state": "waiting_food_list_confirmation",
        "observation_binding": binding,
        "food_list_confirmation": {"binding": binding, "food_indices": [0, 1]},
        "food_list_actor": {"user_id": "user-a", "session_id": "session-a"},
    }
    deadline = datetime.now(UTC) + timedelta(minutes=5)
    job = SimpleNamespace(
        id="task-a",
        household_id="house-a",
        state="running",
        attempt=2,
        lease_until=deadline,
        request_id="request-a",
    )
    record = SimpleNamespace(
        id="receipt-a",
        task_id=job.id,
        household_id=job.household_id,
        event_id="event-a",
        processing_result=prior,
        resolution=None,
    )
    claim = SimpleNamespace(
        task_id=job.id,
        receipt_id=record.id,
        event_id=record.event_id,
        prior=prior,
        lease_until=deadline,
    )
    permissions = SimpleNamespace(active=True)
    monkeypatch.setattr(dispatch_receipts, "active_actor", lambda *_: permissions.active)

    class Session:
        @contextmanager
        def begin(self):
            yield self

        def connection(self, *, execution_options):
            assert execution_options["isolation_level"] == "READ COMMITTED"

        def get(self, model, key, *, with_for_update=False):
            if model is Job:
                assert with_for_update and key == job.id
                return job
            assert model is ReceivedEdgeEvent and key == record.id
            return record

    return Session(), claim, record, job, permissions


def test_completed_item_returns_original_outcome(dispatch_fixture):
    sessions, claim, record, _, _ = dispatch_fixture
    result = {
        "food_index": 0,
        "request_id": "request-a-food-0",
        "result": {"status": "ready"},
        "error": None,
    }
    first = dispatch_confirmed_item(sessions, claim, 0, "request-a-food-0", lambda: result)
    second = dispatch_confirmed_item(
        sessions,
        claim,
        0,
        "request-a-food-0",
        lambda: pytest.fail("item executed twice"),
    )
    assert first == second == result
    assert record.processing_result[RECEIPTS]["0"]["state"] == "completed"


def test_interrupted_item_is_not_replayed(dispatch_fixture):
    sessions, claim, record, _, _ = dispatch_fixture

    def interrupt_item():
        raise RuntimeError("worker stopped after admission")

    with pytest.raises(RuntimeError, match="stopped"):
        dispatch_confirmed_item(sessions, claim, 0, "request-a-food-0", interrupt_item)
    with pytest.raises(DispatchBlocked, match="unknown outcome"):
        dispatch_confirmed_item(
            sessions,
            claim,
            0,
            "request-a-food-0",
            lambda: pytest.fail("item executed twice"),
        )
    assert record.processing_result[RECEIPTS]["0"]["state"] == "running"


@pytest.mark.parametrize("change", ["lease", "permission"])
def test_later_item_stops_after_entitlement_changes(dispatch_fixture, change):
    sessions, claim, record, job, permissions = dispatch_fixture
    dispatch_confirmed_item(sessions, claim, 0, "request-a-food-0", lambda: {"result": "first"})
    if change == "lease":
        job.lease_until = datetime.now(UTC) - timedelta(seconds=1)
    else:
        permissions.active = False
    with pytest.raises(DispatchBlocked):
        dispatch_confirmed_item(
            sessions,
            claim,
            1,
            "request-a-food-1",
            lambda: pytest.fail("second item executed"),
        )
    assert set(record.processing_result[RECEIPTS]) == {"0"}
