"""Durable food-list confirmation for the single-frame device pipeline."""

import json
from hashlib import sha256
from typing import Annotated

from pydantic import Field
from sqlalchemy import select

from app.core.errors import AppError
from app.core.mutations import mutate
from app.core.protocol import DTO
from app.core.security import utcnow
from app.devices.contracts import Digest, Identifier
from app.devices.models import ReceivedEdgeEvent
from app.jobs.models import Job
from app.sessions.models import User, UserSession

Version = Annotated[int, Field(strict=True, ge=0)]


class FixedObservation(DTO):
    event_id: Identifier
    observed_event_version: Version
    inference_run_id: Identifier
    observation_ref: Identifier
    observation_version: Version
    observation_sha256: Digest


class FoodListConfirmation(DTO):
    binding: FixedObservation
    food_indices: Annotated[tuple[Version, ...], Field(min_length=2)]


class FoodListAccepted(DTO):
    task_id: Identifier


class FoodListItem(DTO):
    food_index: Version
    name: str | None
    alternatives: list[str]


class PendingFoodList(DTO):
    binding: FixedObservation
    items: list[FoodListItem]


def fixed_observation(receipt_id, event_id, vision):
    """The receipt stores exactly one initial observation, at version zero."""
    response = vision["response"]
    if (response["event_id"], response["observed_event_version"], response["inference_run_id"]) != (
        event_id,
        0,
        receipt_id,
    ):
        raise ValueError("observation does not belong to this initial receipt")
    canonical = json.dumps(
        vision, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )
    return FixedObservation(
        event_id=event_id,
        observed_event_version=0,
        inference_run_id=receipt_id,
        observation_ref=receipt_id,
        observation_version=0,
        observation_sha256=sha256(canonical.encode("utf-8")).hexdigest(),
    )


def validated_confirmation(receipt_id, event_id, vision, confirmation):
    binding = fixed_observation(receipt_id, event_id, vision)
    items = vision["response"]["items"]
    if confirmation.binding != binding:
        raise ValueError("confirmation binding is not current")
    if len(items) < 2 or sorted(confirmation.food_indices) != list(range(len(items))):
        raise ValueError("confirmation indices must cover the current observation")
    return binding


def receipt_binding(receipt_id, event_id, prior):
    current = fixed_observation(receipt_id, event_id, prior["vision_result"])
    if (
        "observation_binding" in prior
        and FixedObservation.model_validate(prior["observation_binding"]) != current
    ):
        raise ValueError("stored fixed observation digest or binding changed")
    return current


def active_actor(db, household_id, user_id, session_id):
    return (
        db.scalar(
            select(UserSession.id)
            .join(User, User.id == UserSession.user_id)
            .where(
                UserSession.id == session_id,
                User.id == user_id,
                User.household_id == household_id,
                User.active.is_(True),
                UserSession.revoked_at.is_(None),
                UserSession.expires_at > utcnow(),
            )
            .with_for_update(of=(UserSession, User))
        )
        is not None
    )


def event_for_household(db, household_id, event_id):
    event = db.scalar(
        select(ReceivedEdgeEvent).where(
            ReceivedEdgeEvent.household_id == household_id,
            ReceivedEdgeEvent.event_id == event_id,
        )
    )
    if event is None:
        raise AppError(404, "NOT_FOUND", "设备事件不存在")
    return event


def current_food_list(sessions, household_id, event_id):
    with sessions() as db:
        event = event_for_household(db, household_id, event_id)
        job = db.get(Job, event.task_id)
        result = event.processing_result or {}
        if (
            event.resolution is not None
            or job.state != "waiting_user"
            or (result.get("vision_handoff_state") != "waiting_food_list_confirmation")
        ):
            raise AppError(409, "VERSION_CONFLICT", "当前事件没有待确认清单")
        vision = result["vision_result"]
        return PendingFoodList(
            binding=receipt_binding(event.id, event.event_id, result),
            items=[
                FoodListItem(food_index=index, name=item["name"], alternatives=food["alternatives"])
                for index, (item, food) in enumerate(
                    zip(vision["response"]["items"], vision["foods"], strict=True)
                )
            ],
        )


def queue_food_list(sessions, principal, event_id, confirmation, key):
    payload = {"event_id": event_id, **confirmation.model_dump(mode="json")}

    def apply(db, home):
        event = event_for_household(db, home.id, event_id)
        job = db.get(Job, event.task_id, with_for_update=True)
        if not active_actor(db, home.id, principal.user_id, principal.session_id):
            raise AppError(403, "FORBIDDEN", "当前会话无权确认该清单")
        result = event.processing_result or {}
        if (
            event.resolution is not None
            or job.state != "waiting_user"
            or job.attempt != 1
            or (result.get("vision_handoff_state") != "waiting_food_list_confirmation")
        ):
            raise AppError(409, "VERSION_CONFLICT", "当前事件没有待确认清单")
        try:
            receipt_binding(event.id, event.event_id, result)
            validated_confirmation(event.id, event.event_id, result["vision_result"], confirmation)
        except (KeyError, TypeError, ValueError) as error:
            raise AppError(409, "VERSION_CONFLICT", "确认与当前观察或食品下标不匹配") from error
        event.processing_result = {
            **result,
            "food_list_confirmation": confirmation.model_dump(mode="json"),
            "food_list_actor": {"user_id": principal.user_id, "session_id": principal.session_id},
        }
        job.state = "queued"
        job.result = None
        return {"task_id": job.id}

    return FoodListAccepted.model_validate(
        mutate(
            sessions,
            principal,
            key,
            "confirm_device_food_list",
            payload,
            apply,
        )
    )
