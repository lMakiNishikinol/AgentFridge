import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from functools import partial
from time import monotonic
from typing import Annotated

from anyio import to_thread
from fastapi import APIRouter, Depends, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.core.dependencies import CurrentPrincipal
from app.core.errors import AppError
from app.core.security import utcnow
from app.jobs.models import Job
from app.sessions.models import Household, User, UserSession

logger = logging.getLogger("agentfridge.updates")
router = APIRouter(prefix="/api/v1", tags=["updates"])


def read_snapshot(session_factory, principal):
    # Everything including Session creation/closure stays inside this worker thread.
    with session_factory() as db:
        valid = db.scalar(
            select(UserSession.id)
            .join(User, UserSession.user_id == User.id)
            .where(
                UserSession.id == principal.session_id,
                UserSession.user_id == principal.user_id,
                UserSession.revoked_at.is_(None),
                UserSession.expires_at > utcnow(),
                User.active.is_(True),
                User.household_id == principal.household_id,
            )
        )
        if valid is None:
            return None
        household = db.get(Household, principal.household_id)
        rows = db.scalars(
            select(Job)
            .where(Job.household_id == principal.household_id)
            .order_by(Job.updated_at.desc(), Job.id)
            .limit(100)
        ).all()
        return {
            "inventory_version": household.inventory_version,
            "profile_version": household.profile_version,
            "recipes_version": household.recipes_version,
            "tasks": {
                row.id: {
                    "request_id": row.request_id,
                    "state": row.state,
                    "updated_at": row.updated_at.isoformat(),
                }
                for row in rows
            },
        }


def changed_events(previous, snapshot):
    for domain in ("inventory", "profile"):
        key = f"{domain}_version"
        if previous is None or previous[key] != snapshot[key]:
            yield ServerSentEvent(event=f"{domain}.updated", data={key: snapshot[key]})
    if "recipes_version" in snapshot and (
        previous is None or previous.get("recipes_version") != snapshot["recipes_version"]
    ):
        yield ServerSentEvent(
            event="recipes.updated", data={"recipes_version": snapshot["recipes_version"]}
        )
    for task_id, task in snapshot["tasks"].items():
        if previous is None or previous["tasks"].get(task_id) != task:
            yield ServerSentEvent(
                event="task.updated",
                data={"task_id": task_id, "request_id": task["request_id"], "state": task["state"]},
            )


@dataclass(frozen=True)
class UpdatesContext:
    initial: dict
    snapshot_reader: Callable
    poll_seconds: float
    max_seconds: float


def stream_limit_error() -> AppError:
    """Keep every "too many streams" reply shaped the same, including Retry-After."""
    return AppError(429, "RATE_LIMITED", "状态连接数已达上限", headers={"Retry-After": "5"})


async def prepare_updates(request: Request, principal: CurrentPrincipal):
    state = request.app.state
    settings = state.settings
    if state.active_streams >= settings.sse_max_connections:
        raise stream_limit_error()
    snapshot_reader = partial(read_snapshot, state.session_factory, principal)
    initial = await to_thread.run_sync(snapshot_reader)
    if initial is None:
        raise AppError(401, "UNAUTHENTICATED", "会话已失效，请重新登录")
    # All counter changes run on the API event loop; recheck after the awaited query.
    if state.active_streams >= settings.sse_max_connections:
        raise stream_limit_error()
    state.active_streams += 1
    try:
        yield UpdatesContext(
            initial, snapshot_reader, settings.sse_poll_seconds, settings.sse_max_connection_seconds
        )
    finally:
        state.active_streams -= 1


@router.get("/updates", response_class=EventSourceResponse)
async def updates(
    context: Annotated[UpdatesContext, Depends(prepare_updates, scope="request")],
) -> AsyncIterator[ServerSentEvent]:
    # Native FastAPI SSE routes yield events. Preconditions above run before stream headers.
    previous = None
    current = context.initial
    started = monotonic()
    try:
        while current is not None:
            for event in changed_events(previous, current):
                yield event
            previous = current
            if monotonic() - started >= context.max_seconds:
                break
            await asyncio.sleep(context.poll_seconds)
            current = await to_thread.run_sync(context.snapshot_reader)
    except SQLAlchemyError as error:
        logger.warning("sse_database_unavailable", extra={"exception_type": type(error).__name__})
