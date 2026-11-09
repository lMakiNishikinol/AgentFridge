"""Unregistered PostgreSQL ORM. Only A may register or migrate these tables."""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.security import utcnow
from app.db.base import Base, UTCDateTime
from app.sessions.models import ID_TYPE


class TenantIdentity:
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"), primary_key=True)
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)


class AnalysisObservation(TenantIdentity, Base):
    __tablename__ = "analysis_observations"
    __table_args__ = (
        CheckConstraint("version >= 0 AND event_version >= 0 AND item_count >= 0", name="versions"),
    )
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[str] = mapped_column(ID_TYPE)
    event_version: Mapped[int] = mapped_column(Integer)
    inference_run_id: Mapped[str] = mapped_column(ID_TYPE)
    content_digest: Mapped[str] = mapped_column(String(64))
    item_count: Mapped[int] = mapped_column(Integer)
    payload: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class AnalysisItemConfirmation(TenantIdentity, Base):
    __tablename__ = "analysis_item_confirmations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["household_id", "observation_ref", "observation_version"],
            [
                "analysis_observations.household_id",
                "analysis_observations.id",
                "analysis_observations.version",
            ],
        ),
        CheckConstraint("version >= 0 AND food_index >= 0", name="versions"),
    )
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    observation_ref: Mapped[str] = mapped_column(ID_TYPE)
    observation_version: Mapped[int] = mapped_column(Integer)
    food_index: Mapped[int] = mapped_column(Integer)
    raw_request: Mapped[dict] = mapped_column(JSONB)
    provided_fields: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    # A supplies trusted captured facts; this row never proves they were authorized.
    evidence_refs: Mapped[list] = mapped_column(JSONB)
    actor_ref: Mapped[str] = mapped_column(ID_TYPE)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class AnalysisFactEvidence(TenantIdentity, Base):
    __tablename__ = "analysis_fact_evidence"
    __table_args__ = (
        ForeignKeyConstraint(
            ["household_id", "observation_ref", "observation_version"],
            [
                "analysis_observations.household_id",
                "analysis_observations.id",
                "analysis_observations.version",
            ],
        ),
        CheckConstraint("version >= 0 AND food_index >= 0", name="versions"),
    )
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    observation_ref: Mapped[str] = mapped_column(ID_TYPE)
    observation_version: Mapped[int] = mapped_column(Integer)
    food_index: Mapped[int] = mapped_column(Integer)
    field_path: Mapped[str] = mapped_column(String(255))
    value: Mapped[dict] = mapped_column(JSONB)
    source_kind: Mapped[str] = mapped_column(String(64))
    source_ref: Mapped[str] = mapped_column(ID_TYPE)
    source_version: Mapped[str] = mapped_column(String(255))
    actor_ref: Mapped[str | None] = mapped_column(ID_TYPE, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class AnalysisAttempt(TenantIdentity, Base):
    __tablename__ = "analysis_attempts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["household_id", "observation_ref", "observation_version"],
            [
                "analysis_observations.household_id",
                "analysis_observations.id",
                "analysis_observations.version",
            ],
        ),
        CheckConstraint(
            "input_version >= 0 AND confirmation_version >= 0 AND food_index >= 0 "
            "AND execution_generation >= 0 AND lease_generation >= 0",
            name="versions",
        ),
        CheckConstraint("state IN ('active','cancelled','superseded','completed')", name="state"),
    )
    task_id: Mapped[str] = mapped_column(ForeignKey("jobs.id"))
    subject_user_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    observation_ref: Mapped[str] = mapped_column(ID_TYPE)
    observation_version: Mapped[int] = mapped_column(Integer)
    food_index: Mapped[int] = mapped_column(Integer)
    input_version: Mapped[int] = mapped_column(Integer)
    confirmation_version: Mapped[int] = mapped_column(Integer)
    execution_generation: Mapped[int] = mapped_column(Integer)
    lease_generation: Mapped[int] = mapped_column(Integer)
    lease_until: Mapped[datetime] = mapped_column(UTCDateTime())
    execution_not_after: Mapped[datetime] = mapped_column(UTCDateTime())
    state: Mapped[str] = mapped_column(String(16))
    binding: Mapped[dict] = mapped_column(JSONB)
    frozen_input: Mapped[dict] = mapped_column(JSONB)
    input_digest: Mapped[str] = mapped_column(String(64))


class AnalysisAuthority(TenantIdentity, Base):
    __tablename__ = "analysis_authorities"
    __table_args__ = (
        ForeignKeyConstraint(
            ["household_id", "analysis_attempt_id"],
            ["analysis_attempts.household_id", "analysis_attempts.id"],
        ),
        CheckConstraint("revision >= 0", name="revision"),
    )
    revision: Mapped[int] = mapped_column(Integer, primary_key=True)
    analysis_attempt_id: Mapped[str] = mapped_column(ID_TYPE)
    service_identity: Mapped[str] = mapped_column(ID_TYPE)
    purposes: Mapped[list] = mapped_column(JSONB)
    scope: Mapped[dict] = mapped_column(JSONB)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime())
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class AnalysisSourceVersion(TenantIdentity, Base):
    """Three record kinds share version storage; reference identities remain distinct."""

    __tablename__ = "analysis_source_versions"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('nutrition_record','storage_rule','source_version')", name="kind"
        ),
        CheckConstraint("state_revision >= 0", name="state_revision"),
    )
    kind: Mapped[str] = mapped_column(String(32), primary_key=True)
    version_key: Mapped[str] = mapped_column(String(1024, collation="C"), primary_key=True)
    version: Mapped[Any] = mapped_column(JSONB)
    content_digest: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict] = mapped_column(JSONB)
    source_refs: Mapped[list] = mapped_column(JSONB)
    state_revision: Mapped[int] = mapped_column(Integer, default=0)
    valid_until: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    withdrawn_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    superseded_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class AnalysisDataView(TenantIdentity, Base):
    __tablename__ = "analysis_data_views"
    __table_args__ = (
        ForeignKeyConstraint(
            ["household_id", "analysis_attempt_id"],
            ["analysis_attempts.household_id", "analysis_attempts.id"],
        ),
        CheckConstraint("expires_at > created_at AND revision >= 0", name="validity"),
    )
    analysis_attempt_id: Mapped[str] = mapped_column(ID_TYPE)
    revision: Mapped[int] = mapped_column(Integer, default=0)
    manifest: Mapped[dict] = mapped_column(JSONB)
    manifest_digest: Mapped[str] = mapped_column(String(64))
    expected: Mapped[dict] = mapped_column(JSONB)
    as_of: Mapped[datetime] = mapped_column(UTCDateTime())
    frozen_input_digest: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime())


class AnalysisResult(TenantIdentity, Base):
    __tablename__ = "analysis_results"
    __table_args__ = (
        ForeignKeyConstraint(
            ["household_id", "analysis_attempt_id"],
            ["analysis_attempts.household_id", "analysis_attempts.id"],
        ),
        ForeignKeyConstraint(
            ["household_id", "data_view_ref"],
            ["analysis_data_views.household_id", "analysis_data_views.id"],
        ),
    )
    analysis_attempt_id: Mapped[str] = mapped_column(ID_TYPE)
    data_view_ref: Mapped[str] = mapped_column(ID_TYPE)
    request_digest: Mapped[str] = mapped_column(String(64))
    payload_digest: Mapped[str] = mapped_column(String(64))
    snapshot: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class AnalysisCurrentPublication(Base):
    __tablename__ = "analysis_current_publications"
    __table_args__ = (
        ForeignKeyConstraint(
            ["household_id", "result_ref"], ["analysis_results.household_id", "analysis_results.id"]
        ),
        CheckConstraint(
            "pointer_version >= 1 AND input_version >= 0 "
            "AND execution_generation >= 0 AND authority_revision >= 0",
            name="versions",
        ),
    )
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"), primary_key=True)
    subject_user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    event_id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    food_index: Mapped[int] = mapped_column(Integer, primary_key=True)
    result_ref: Mapped[str] = mapped_column(ID_TYPE)
    pointer_version: Mapped[int] = mapped_column(Integer)
    input_version: Mapped[int] = mapped_column(Integer)
    execution_generation: Mapped[int] = mapped_column(Integer)
    authority_revision: Mapped[int] = mapped_column(Integer)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class AnalysisOperationReceipt(TenantIdentity, Base):
    __tablename__ = "analysis_operation_receipts"
    __table_args__ = (
        UniqueConstraint(
            "household_id",
            "service_identity",
            "operation_id",
            "action",
            name="uq_analysis_operation_identity",
        ),
        CheckConstraint("action IN ('freeze','publish','archive')", name="action"),
    )
    service_identity: Mapped[str] = mapped_column(ID_TYPE)
    operation_id: Mapped[str] = mapped_column(ID_TYPE)
    action: Mapped[str] = mapped_column(String(16))
    request_digest: Mapped[str] = mapped_column(String(64))
    original_receipt: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


INTERNAL_TABLES = (
    AnalysisObservation,
    AnalysisItemConfirmation,
    AnalysisFactEvidence,
    AnalysisAttempt,
    AnalysisAuthority,
    AnalysisSourceVersion,
    AnalysisDataView,
    AnalysisResult,
    AnalysisCurrentPublication,
    AnalysisOperationReceipt,
)
