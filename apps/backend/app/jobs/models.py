from datetime import datetime
from typing import Any

from sqlalchemy import JSON, CheckConstraint, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.security import utcnow
from app.db.base import Base, UTCDateTime
from app.sessions.models import ID_TYPE


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint("attempt >= 0", name="attempt_nonnegative"),
        CheckConstraint("lease_generation >= 0", name="lease_generation_nonnegative"),
        CheckConstraint(
            "state IN ('queued','running','waiting_user','retryable','succeeded','failed')",
            name="state_valid",
        ),
        Index("ix_jobs_household_id_updated_at", "household_id", "updated_at"),
        Index("ix_jobs_state_next_run_at", "state", "next_run_at"),
    )
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"))
    request_id: Mapped[str] = mapped_column(String(128))
    kind: Mapped[str] = mapped_column(String(64))
    dedupe_key: Mapped[str] = mapped_column(String(191, collation="C"), unique=True)
    state: Mapped[str] = mapped_column(String(16), default="queued")
    attempt: Mapped[int] = mapped_column(Integer, default=0)
    # worker 每次认领 +1；只有当前代次的回执可采纳。
    lease_generation: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    payload_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    next_run_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class JobInvocation(Base):
    """发起外部调用前登记的调用与 checkpoint；重启后复用同一标识恢复。

    同一逻辑调用（同一 ``request_digest``）在恢复时不新建行，只推进租约代次；
    ``result_digest`` 区分"已应用"与"结果冲突"，未知结果按本行状态对账。
    """

    __tablename__ = "job_invocations"
    __table_args__ = (
        CheckConstraint(
            "state IN ('claimed','applied','outcome_unknown')", name="state_valid"
        ),
        CheckConstraint(
            "input_version >= 0 AND execution_generation >= 1 AND lease_generation >= 1",
            name="versions",
        ),
        Index("ix_job_invocations_task_id", "task_id"),
        Index("ix_job_invocations_request_id", "request_id"),
        Index("ix_job_invocations_state", "state"),
    )
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"))
    task_id: Mapped[str] = mapped_column(ForeignKey("jobs.id"))
    conversation_id: Mapped[str | None] = mapped_column(
        ForeignKey("chat_conversations.id"), nullable=True
    )
    request_id: Mapped[str] = mapped_column(String(128, collation="C"))
    checkpoint_id: Mapped[str] = mapped_column(ID_TYPE)
    input_version: Mapped[int] = mapped_column(Integer)
    execution_generation: Mapped[int] = mapped_column(Integer)
    lease_generation: Mapped[int] = mapped_column(Integer)
    lease_until: Mapped[datetime] = mapped_column(UTCDateTime())
    execution_not_after: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    reply_deadline_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    request_digest: Mapped[str] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(16))
    result_digest: Mapped[str | None] = mapped_column(String(64), nullable=True)
    response: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    applied_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)

