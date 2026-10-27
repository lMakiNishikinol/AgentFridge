from fastapi import APIRouter, Request

from app.core.dependencies import CurrentPrincipal
from app.core.protocol import Envelope, success
from app.jobs.schemas import TaskData
from app.jobs.service import get_task

router = APIRouter(prefix="/api/v1/tasks", tags=["tasks"])


@router.get("/{task_id}", response_model=Envelope[TaskData])
def task(task_id: str, request: Request, principal: CurrentPrincipal):
    data = get_task(request.app.state.session_factory, task_id, principal.household_id)
    return success(request.state.request_id, data)
