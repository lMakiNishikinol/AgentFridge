from datetime import date, datetime

from sqlalchemy import JSON, BigInteger, Date, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, UTCDateTime
from app.sessions.models import ID_TYPE


class MealOccasion(Base):
    __tablename__ = "meal_occasions"

    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"))
    recipe_id: Mapped[str | None] = mapped_column(ForeignKey("recipe_history.id"))
    setting: Mapped[str] = mapped_column(String(12))
    occurred_on: Mapped[date | None] = mapped_column(Date)
    preparation_id: Mapped[str | None] = mapped_column(ID_TYPE)
    actual_recipe: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    version: Mapped[int] = mapped_column(Integer)
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class NightEvidenceRevision(Base):
    __tablename__ = "night_evidence_revisions"
    __table_args__ = (UniqueConstraint("household_id", "record_id", "revision"),)

    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"), primary_key=True)
    cursor: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    record_id: Mapped[str] = mapped_column(ID_TYPE)
    revision: Mapped[int] = mapped_column(Integer)
    record: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))


class NightLearningState(Base):
    __tablename__ = "night_learning_states"

    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"), primary_key=True)
    source_cursor: Mapped[int] = mapped_column(BigInteger)
    consumed_cursor: Mapped[int] = mapped_column(BigInteger)
    learning_version: Mapped[int] = mapped_column(Integer)
    projected_on: Mapped[date | None] = mapped_column(Date)
    view: Mapped[dict] = mapped_column(JSON)
    reviewed: Mapped[list] = mapped_column(JSON)
    withdrawals: Mapped[dict] = mapped_column(JSON)


class NightLearningBatch(Base):
    __tablename__ = "night_learning_batches"

    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"))
    snapshot_ref: Mapped[str] = mapped_column(ID_TYPE, unique=True)
    snapshot: Mapped[dict] = mapped_column(JSON)
    reviewed_result: Mapped[list | None] = mapped_column(JSON(none_as_null=True))
    command: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime())


class NightLearningOperation(Base):
    __tablename__ = "night_learning_operations"

    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"))
    batch_id: Mapped[str] = mapped_column(ForeignKey("night_learning_batches.id"), unique=True)
    request_hash: Mapped[str] = mapped_column(String(64))
    receipt: Mapped[dict] = mapped_column(JSON)


class NightPlanningContext(Base):
    __tablename__ = "night_planning_contexts"

    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"))
    task_id: Mapped[str] = mapped_column(ID_TYPE)
    principal_id: Mapped[str] = mapped_column(ID_TYPE)
    scope: Mapped[dict] = mapped_column(JSON)
    evidence_context: Mapped[dict] = mapped_column(JSON)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime())
