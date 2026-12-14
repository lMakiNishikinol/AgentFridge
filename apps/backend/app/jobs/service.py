import logging

from sqlalchemy import select

from app.chat.models import ChatRound
from app.core.errors import AppError
from app.core.security import utcnow
from app.jobs.models import Job, JobInvocation
from app.jobs.repository import find_task
from app.jobs.schemas import TaskData

logger = logging.getLogger("agentfridge.jobs")


def _terminal_error_code(previous_code: str | None, *, retryable: bool) -> str:
    if not retryable:
        return "WORKER_LEASE_EXPIRED"
    if previous_code == "VERSION_CONFLICT":
        return "VERSION_CONFLICT_RETRY_EXHAUSTED"
    return previous_code or "RETRYABLE_TASK_TERMINAL"


def _terminal_error_message(previous_code: str | None, *, retryable: bool) -> str:
    if previous_code == "VERSION_CONFLICT":
        return "家庭输入版本冲突，自动重试已用尽，任务已终止"
    if retryable:
        return "任务未能自动恢复，已终止"
    return "任务执行租约已过期，任务已终止"


def _expire_chat_worker(session_factory, task_id: str, household_id: str) -> None:
    with session_factory.begin() as db:
        row = db.scalar(
            select(Job)
            .where(
                Job.id == task_id,
                Job.household_id == household_id,
                Job.kind == "chat",
                Job.state.in_(("running", "retryable")),
            )
            .with_for_update()
        )
        if row is None:
            return
        invocation = db.scalar(
            select(JobInvocation)
            .where(JobInvocation.task_id == row.id, JobInvocation.state == "claimed")
            .order_by(JobInvocation.created_at.desc())
            .limit(1)
            .with_for_update()
        )
        deadline = row.lease_until or (invocation.lease_until if invocation else None)
        was_retryable = row.state == "retryable"
        if not was_retryable and deadline is not None and deadline > utcnow():
            return
        if invocation is not None:
            invocation.state = "outcome_unknown"
        round_ = (
            db.get(ChatRound, invocation.request_id, with_for_update=True)
            if invocation
            else db.scalar(
                select(ChatRound)
                .where(ChatRound.task_id == row.id, ChatRound.state == "queued")
                .with_for_update()
            )
        )
        if round_ is not None and round_.state == "queued":
            round_.state = "failed"
        previous_code = (row.error or {}).get("code")
        error_code = _terminal_error_code(previous_code, retryable=was_retryable)
        row.state = "failed"
        row.lease_until = None
        row.error = {
            "code": error_code,
            "message": _terminal_error_message(previous_code, retryable=was_retryable),
            "details": {"previous_error_code": previous_code} if was_retryable else None,
        }
        logger.error(
            "job_state_transition",
            extra={
                "task_id": row.id,
                "request_id": row.request_id,
                "state": "failed",
                "error_code": error_code,
            },
        )


def get_task(session_factory, task_id: str, household_id: str) -> TaskData:
    _expire_chat_worker(session_factory, task_id, household_id)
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
