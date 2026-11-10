"""Session-injected PostgreSQL storage. No engine, transaction ownership or commit."""

from copy import deepcopy
from datetime import UTC, datetime

from sqlalchemy import func, inspect, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.analysis_data.models import (
    AnalysisAttempt,
    AnalysisAuthority,
    AnalysisCurrentPublication,
    AnalysisDataView,
    AnalysisFactEvidence,
    AnalysisItemConfirmation,
    AnalysisObservation,
    AnalysisOperationReceipt,
    AnalysisResult,
    AnalysisSourceVersion,
)
from app.analysis_data.schemas import canonical_digest
from app.core.security import new_id
from app.jobs.models import Job
from app.sessions.models import Household


class StorageConflict(RuntimeError):
    """Caller must roll back the complete transaction, not continue after this exception."""


class Repository:
    def __init__(self, db: Session):
        if not db.in_transaction():
            raise RuntimeError("Caller must begin a transaction and inject its Session")
        self.db = db

    def now(self):
        return self.db.scalar(select(func.clock_timestamp()))

    def lock_home(self, household_id):
        row = self.db.scalar(
            select(Household).where(Household.id == household_id).with_for_update()
        )
        if row is None:
            raise StorageConflict("SCOPE_MISMATCH")

    def receipt(self, identity, operation_id, action):
        return self.db.scalar(
            select(AnalysisOperationReceipt)
            .where(
                AnalysisOperationReceipt.household_id == identity.household_id,
                AnalysisOperationReceipt.service_identity == identity.service_identity,
                AnalysisOperationReceipt.operation_id == operation_id,
                AnalysisOperationReceipt.action == action,
            )
            .with_for_update()
        )

    def lock_context(self, binding, expected):
        # Shared order: household -> receipt -> job -> attempt -> authority -> sources -> view.
        job = self.db.scalar(
            select(Job)
            .where(Job.id == binding.task_id, Job.household_id == binding.household_id)
            .with_for_update()
        )
        attempt = self.db.scalar(
            select(AnalysisAttempt)
            .where(
                AnalysisAttempt.household_id == binding.household_id,
                AnalysisAttempt.id == binding.analysis_attempt_id,
            )
            .with_for_update()
        )
        authority = self.db.scalar(
            select(AnalysisAuthority)
            .where(
                AnalysisAuthority.household_id == binding.household_id,
                AnalysisAuthority.id == expected.authority_ref,
                AnalysisAuthority.revision == expected.authority_revision,
            )
            .with_for_update()
        )
        if job is None or attempt is None or authority is None:
            raise StorageConflict("UNVERIFIABLE")
        # These are structural checks, not a replacement for A's latest-version authority.
        if (
            attempt.task_id != job.id
            or attempt.binding != binding.model_dump(mode="json")
            or authority.analysis_attempt_id != attempt.id
        ):
            raise StorageConflict("SCOPE_MISMATCH")
        return job, attempt, authority

    def view(self, household_id, view_ref, *, lock=False):
        statement = select(AnalysisDataView).where(
            AnalysisDataView.household_id == household_id, AnalysisDataView.id == view_ref
        )
        return self.db.scalar(statement.with_for_update() if lock else statement)

    def reference(self, household_id, ref, *, lock=True):
        statement = select(AnalysisSourceVersion).where(
            AnalysisSourceVersion.household_id == household_id,
            AnalysisSourceVersion.kind == ref.kind,
            AnalysisSourceVersion.id == ref.id,
            AnalysisSourceVersion.version_key == ref.key()[2],
        )
        return self.db.scalar(statement.with_for_update() if lock else statement)

    def stage(self, row):
        self.db.add(row)

    def result(self, household_id, result_ref):
        """Historical snapshot lookup only; not a current-publication or authorization check."""
        return self.db.scalar(
            select(AnalysisResult).where(
                AnalysisResult.household_id == household_id, AnalysisResult.id == result_ref
            )
        )

    def save_receipt(self, identity, operation_id, action, request_digest, receipt):
        row = AnalysisOperationReceipt(
            household_id=identity.household_id,
            id=new_id("arcpt"),
            service_identity=identity.service_identity,
            operation_id=operation_id,
            action=action,
            request_digest=request_digest,
            original_receipt=deepcopy(receipt),
        )
        self.db.add(row)
        return row.id

    def append_immutable(self, row, fields):
        """A's trusted creation path only. Equality is content idempotency, not permission."""
        mapper = inspect(type(row))
        identity = tuple(getattr(row, col.key) for col in mapper.primary_key)
        old = self.db.get(type(row), identity)

        def json_value(value):
            if isinstance(value, datetime):
                if value.tzinfo is None:
                    raise ValueError("Aware timestamp required")
                return value.astimezone(UTC).isoformat()
            return value

        payload = {field: json_value(getattr(row, field)) for field in fields}
        if old is not None:
            previous = {field: json_value(getattr(old, field)) for field in fields}
            if canonical_digest(previous) != canonical_digest(payload):
                raise StorageConflict("VERSION_CONFLICT")
            return old
        self.db.add(row)
        return row

    def observation(self, binding):
        return self.db.get(
            AnalysisObservation,
            {
                "household_id": binding.household_id,
                "id": binding.observation_ref,
                "version": binding.observation_version,
            },
        )

    def pointer(self, binding):
        return self.db.scalar(
            select(AnalysisCurrentPublication)
            .where(
                AnalysisCurrentPublication.household_id == binding.household_id,
                AnalysisCurrentPublication.subject_user_id == binding.subject_user_id,
                AnalysisCurrentPublication.event_id == binding.event_id,
                AnalysisCurrentPublication.food_index == binding.food_index,
            )
            .with_for_update()
        )

    @staticmethod
    def pointer_statement(binding, expected, result_ref, pointer_version, valid_until):
        values = dict(
            result_ref=result_ref,
            input_version=binding.input_version,
            execution_generation=expected.execution_generation,
            authority_revision=expected.authority_revision,
            pointer_version=pointer_version + 1,
            updated_at=func.clock_timestamp(),
        )
        table = AnalysisCurrentPublication.__table__
        if pointer_version == 0:
            # INSERT SELECT checks the database clock even when no slot exists yet.
            columns = ["household_id", "subject_user_id", "event_id", "food_index", *values]
            from sqlalchemy import literal

            selected = select(
                *[
                    literal(value) if not hasattr(value, "compile") else value
                    for value in [
                        binding.household_id,
                        binding.subject_user_id,
                        binding.event_id,
                        binding.food_index,
                        *values.values(),
                    ]
                ]
            ).where(func.clock_timestamp() < valid_until)
            return (
                insert(table)
                .from_select(columns, selected)
                .on_conflict_do_nothing(
                    index_elements=["household_id", "subject_user_id", "event_id", "food_index"]
                )
                .returning(table.c.pointer_version)
            )
        return (
            update(table)
            .where(
                table.c.household_id == binding.household_id,
                table.c.subject_user_id == binding.subject_user_id,
                table.c.event_id == binding.event_id,
                table.c.food_index == binding.food_index,
                table.c.pointer_version == pointer_version,
                table.c.input_version <= binding.input_version,
                table.c.execution_generation <= expected.execution_generation,
                table.c.authority_revision <= expected.authority_revision,
                func.clock_timestamp() < valid_until,
            )
            .values(**values)
            .returning(table.c.pointer_version)
        )

    def advance_pointer(self, binding, expected, result_ref, pointer_version, valid_until):
        # Flush only the new immutable result so its composite FK exists for the pointer.
        self.db.flush()
        version = self.db.scalar(
            self.pointer_statement(binding, expected, result_ref, pointer_version, valid_until)
        )
        if version is None:
            raise StorageConflict("VERSION_CONFLICT")
        return version


CREATION_FIELDS = {
    AnalysisObservation: (
        "event_id",
        "event_version",
        "inference_run_id",
        "content_digest",
        "item_count",
        "payload",
    ),
    AnalysisItemConfirmation: (
        "observation_ref",
        "observation_version",
        "food_index",
        "raw_request",
        "provided_fields",
        "evidence_refs",
        "actor_ref",
    ),
    AnalysisFactEvidence: (
        "observation_ref",
        "observation_version",
        "food_index",
        "field_path",
        "value",
        "source_kind",
        "source_ref",
        "source_version",
        "actor_ref",
    ),
    AnalysisAttempt: (
        "binding",
        "frozen_input",
        "input_digest",
        "task_id",
        "subject_user_id",
        "observation_ref",
        "observation_version",
        "food_index",
        "input_version",
        "confirmation_version",
        "execution_generation",
        "lease_generation",
        "lease_until",
        "execution_not_after",
        "state",
    ),
    AnalysisAuthority: (
        "analysis_attempt_id",
        "service_identity",
        "purposes",
        "scope",
        "expires_at",
        "revoked_at",
    ),
    AnalysisSourceVersion: ("payload", "source_refs", "content_digest"),
}
