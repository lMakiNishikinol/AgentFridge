"""Record food analysis admission and results under the device job lock."""

from app.core.security import utcnow
from app.devices.confirmation import FoodListConfirmation, active_actor, receipt_binding
from app.devices.models import ReceivedEdgeEvent
from app.jobs.models import Job

RECEIPTS = "food_dispatch_receipts"


class DispatchBlocked(RuntimeError):
    """The worker cannot safely start or complete another item."""


def _locked_dispatch(db, claim, food_index, request_id):
    db.connection(execution_options={"isolation_level": "READ COMMITTED"})
    job = db.get(Job, claim.task_id, with_for_update=True)
    if (
        job is None
        or job.state != "running"
        or job.attempt != 2
        or job.lease_until != claim.lease_until
        or job.lease_until <= utcnow()
        or request_id != f"{job.request_id}-food-{food_index}"
    ):
        raise DispatchBlocked("device analysis job or lease changed")
    event = db.get(ReceivedEdgeEvent, claim.receipt_id)
    if (
        event is None
        or event.task_id != job.id
        or event.household_id != job.household_id
        or event.event_id != claim.event_id
        or event.resolution is not None
    ):
        raise DispatchBlocked("device receipt no longer matches the task")
    prior = event.processing_result or {}
    original = claim.prior or {}
    try:
        binding = receipt_binding(event.id, event.event_id, prior)
        confirmation = FoodListConfirmation.model_validate(prior["food_list_confirmation"])
    except (KeyError, TypeError, ValueError) as exc:
        raise DispatchBlocked("invalid stored confirmation") from exc
    if (
        prior.get("vision_handoff_state") != "waiting_food_list_confirmation"
        or prior.get("food_list_confirmation") != original.get("food_list_confirmation")
        or prior.get("vision_request") != original.get("vision_request")
        or confirmation.binding != binding
        or food_index not in confirmation.food_indices
        or food_index >= len(prior["vision_result"]["response"]["items"])
    ):
        raise DispatchBlocked("confirmation no longer authorizes this item")
    actor = prior.get("food_list_actor") or {}
    if actor != original.get("food_list_actor") or not active_actor(
        db, event.household_id, actor.get("user_id"), actor.get("session_id")
    ):
        raise DispatchBlocked("food list authorization expired or changed")
    if job.lease_until <= utcnow():
        raise DispatchBlocked("device analysis lease expired during authorization")
    return event, prior


def dispatch_confirmed_item(sessions, claim, food_index, request_id, invoke):
    key = str(food_index)
    with sessions.begin() as db:
        event, prior = _locked_dispatch(db, claim, food_index, request_id)
        receipts = prior.get(RECEIPTS) or {}
        existing = receipts.get(key)
        if existing is not None:
            if existing["request_id"] == request_id and existing["state"] == "completed":
                return existing["outcome"]
            raise DispatchBlocked("the prior item execution has an unknown outcome")
        event.processing_result = {
            **prior,
            RECEIPTS: {**receipts, key: {"request_id": request_id, "state": "running"}},
        }

    outcome = invoke()
    with sessions.begin() as db:
        event, prior = _locked_dispatch(db, claim, food_index, request_id)
        receipts = prior[RECEIPTS]
        if receipts.get(key) != {"request_id": request_id, "state": "running"}:
            raise DispatchBlocked("the item execution receipt changed")
        event.processing_result = {
            **prior,
            RECEIPTS: {
                **receipts,
                key: {"request_id": request_id, "state": "completed", "outcome": outcome},
            },
        }
    return outcome
