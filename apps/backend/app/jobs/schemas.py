from datetime import datetime
from typing import Literal

from app.core.protocol import DTO, ErrorBody

TaskState = Literal["queued", "running", "waiting_user", "retryable", "succeeded", "failed"]


class TaskResult(DTO):
    reply: str
    domain: str
    stage: str
    result_ref: str | None
    review_status: Literal["not_required", "passed", "blocked", "need_input", "failed"]
    missing_fields: list[str]


class TaskData(DTO):
    request_id: str
    kind: str
    state: TaskState
    result: TaskResult | None
    error: ErrorBody | None
    attempt: int
    updated_at: datetime
