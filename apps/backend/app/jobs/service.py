from sqlalchemy import select

from app.chat.models import ChatRound
from app.core.errors import AppError
from app.jobs.repository import find_task
from app.jobs.schemas import TaskData


def get_task(session_factory, task_id: str, household_id: str) -> TaskData:
    with session_factory() as db:
        row = find_task(db, task_id, household_id)
        if row is None:
            raise AppError(404, "NOT_FOUND", "任务不存在")
        pending = db.scalar(
            select(ChatRound.request_id).where(
                ChatRound.task_id == task_id, ChatRound.state == "waiting_user"
            )
        )
        return TaskData(
            request_id=row.request_id,
            kind=row.kind,
            state=row.state,
            result=row.result,
            error=row.error,
            attempt=row.attempt,
            updated_at=row.updated_at,
            pending_reply_to_request_id=pending,
        )
