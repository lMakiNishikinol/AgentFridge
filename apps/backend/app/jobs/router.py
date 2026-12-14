from fastapi import APIRouter, BackgroundTasks, Request

from app.chat import service as chat_service
from app.core.dependencies import CurrentPrincipal
from app.core.protocol import Envelope, success
from app.jobs.schemas import TaskData
from app.jobs.service import get_task

router = APIRouter(prefix="/api/v1/tasks", tags=["tasks"])


@router.get("/{task_id}", response_model=Envelope[TaskData])
def task(task_id: str, request: Request, principal: CurrentPrincipal, background: BackgroundTasks):
    session_factory = request.app.state.session_factory
    recovered = chat_service.recover_retryable_conflict(
        session_factory,
        task_id,
        principal.household_id,
        request.app.state.settings.agentarts_timeout,
    )
    if recovered is not None:
        accepted, route_id = recovered
        background.add_task(
            chat_service.run_round,
            session_factory,
            principal.household_id,
            request.app.state.cloud_runtime,
            accepted,
            route_id,
            request.app.state.updates_notifier,
        )
    data = get_task(session_factory, task_id, principal.household_id)
    return success(request.state.request_id, data)
