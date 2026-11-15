"""Internal services in caller's transaction. A owns identity, authority and task completion.

Offline state-machine tests do not establish transactional/concurrent correctness.
No Session.begin/commit/rollback, network call, model execution or nutrient arithmetic.
"""

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from pydantic import ValidationError

from app.analysis_data.models import (
    AnalysisAttempt,
    AnalysisDataView,
    AnalysisFactEvidence,
    AnalysisItemConfirmation,
    AnalysisObservation,
    AnalysisResult,
    AnalysisSourceVersion,
)
from app.analysis_data.repository import CREATION_FIELDS, Repository, StorageConflict
from app.analysis_data.schemas import (
    Binding,
    CandidateEligibility,
    ExpectedVersions,
    FrozenInput,
    InternalManifest,
    InternalRecord,
    ManifestRef,
    Policies,
    PublicationState,
    ResultSubmission,
    canonical_digest,
    read_manifest,
    validate_json,
    version_key,
)
from app.core.security import new_id


@dataclass(frozen=True)
class ServiceIdentity:
    """A must construct after authentication, never from untrusted model business input."""

    household_id: str
    service_identity: str


@dataclass(frozen=True)
class AuthorityDecision:
    allowed: bool
    reason_codes: tuple[str, ...] = ("UNVERIFIABLE",)
    valid_until: datetime | None = None
    authority_revision: int | None = None


class AuthorityGateway(Protocol):
    def verify_creation(self, db, identity, binding, expected, row) -> AuthorityDecision:
        """A authorizes the actual creation content, not just a purpose string."""
        ...

    def verify(self, db, identity, binding, expected, purpose) -> AuthorityDecision:
        """A checks latest authority in this transaction, including task/input/lease generations.

        Must check the requested purpose, subject ownership and all observation/confirmation
        bindings. Successful permission for compute does not imply publish/archive/read.
        No remote/model calls. Never use an authority DTO sent by the model as proof.
        """
        ...

    def complete_task(self, db, identity, submission, result_ref):
        """A's guarded task transition, same transaction; raise on conflict, never commit."""
        ...


class CandidateAssessor(Protocol):
    def assess(self, record: InternalRecord, frozen_input: dict) -> CandidateEligibility:
        """A-frozen applicability adapter, distinct from view publication state."""
        ...


class UnavailableAuthority:
    def verify_creation(self, db, identity, binding, expected, row):
        return AuthorityDecision(False)

    def verify(self, db, identity, binding, expected, purpose):
        return AuthorityDecision(False)

    def complete_task(self, db, identity, submission, result_ref):
        raise StorageConflict("UNVERIFIABLE")


class BlockedOperation(RuntimeError):
    def __init__(self, *reason_codes):
        self.reason_codes = tuple(reason_codes) or ("UNVERIFIABLE",)
        super().__init__(",".join(self.reason_codes))


class AnalysisDataService:
    def __init__(self, repository, *, authority=None, assessor=None):
        self.repo = repository
        self.authority = authority or UnavailableAuthority()
        self.assessor = assessor

    def _guard(self, identity, binding, expected, purpose):
        if binding.household_id != identity.household_id:
            raise BlockedOperation("SCOPE_MISMATCH")
        verifier = getattr(self.authority, "verify", None)
        if not callable(verifier):
            raise BlockedOperation("UNVERIFIABLE")
        try:
            decision = verifier(self.repo.db, identity, binding, expected, purpose)
        except NotImplementedError as exc:
            raise BlockedOperation("UNVERIFIABLE") from exc
        return self._check_decision(decision, expected, purpose)

    def _check_decision(self, decision, expected, purpose):
        if not isinstance(decision, AuthorityDecision) or type(decision.allowed) is not bool:
            raise BlockedOperation("UNVERIFIABLE")
        if not decision.allowed or decision.reason_codes:
            raise BlockedOperation(*decision.reason_codes)
        if (
            not isinstance(decision.valid_until, datetime)
            or decision.valid_until.tzinfo is None
            or decision.valid_until.utcoffset() is None
        ):
            raise BlockedOperation("UNVERIFIABLE")
        if self.repo.now() >= decision.valid_until:
            raise BlockedOperation("LEASE_EXPIRED")
        if type(decision.authority_revision) is not int or decision.authority_revision < 0:
            # The request's expected revision is not a verified current revision.
            raise BlockedOperation("UNVERIFIABLE")
        if purpose in {"analysis:compute", "analysis:publish"} and (
            decision.authority_revision != expected.authority_revision
        ):
            raise BlockedOperation("VERSION_CONFLICT")
        return decision

    def _replay(self, identity, binding, expected, operation_id, action, digest):
        self.repo.lock_home(identity.household_id)
        receipt = self.repo.receipt(identity, operation_id, action)
        if receipt is None:
            return None
        # Replays require current read permission, but never require/regrant publication.
        self._guard(identity, binding, expected, "analysis:read")
        if receipt.request_digest != digest:
            raise BlockedOperation("IDEMPOTENCY_CONFLICT")
        return {
            **deepcopy(receipt.original_receipt),
            "receipt_ref": receipt.id,
            "idempotent_hit": True,
        }

    def _assess(self, records, frozen_input):
        result = []
        for record in records:
            if record.ref.kind == "source_version":
                continue
            if self.assessor is None:
                raise BlockedOperation("INTERFACE_NOT_FROZEN")
            assess = getattr(self.assessor, "assess", None)
            if not callable(assess):
                raise BlockedOperation("UNVERIFIABLE")
            try:
                value = assess(record.model_copy(deep=True), deepcopy(frozen_input))
            except NotImplementedError as exc:
                raise BlockedOperation("UNVERIFIABLE") from exc
            if not isinstance(value, CandidateEligibility):
                raise BlockedOperation("UNVERIFIABLE")
            try:
                # model_copy/model_construct and mutable lists bypass initial validation.
                value = CandidateEligibility.model_validate(value.model_dump(mode="python"))
            except ValidationError as exc:
                raise BlockedOperation("UNVERIFIABLE") from exc
            result.append({"ref": record.ref.model_dump(), **value.model_dump()})
        return result

    def _collect(self, identity, selected_refs):
        found, pending = {}, list(selected_refs)
        while pending:
            ref = pending.pop()
            if ref.key() in found:
                if found[ref.key()].ref != ref:
                    raise BlockedOperation("VERSION_CONFLICT")
                continue
            if len(found) >= 500:
                raise BlockedOperation("SCOPE_MISMATCH")
            row = self.repo.reference(identity.household_id, ref, lock=False)
            if row is None or row.content_digest != ref.content_digest:
                raise BlockedOperation("UNVERIFIABLE")
            if row.version_key != version_key(row.version) or row.version_key != ref.key()[2]:
                raise BlockedOperation("VERSION_CONFLICT")
            record = InternalRecord(ref=ref, record=deepcopy(row.payload))
            if [r.model_dump() for r in record.source_refs] != row.source_refs:
                raise BlockedOperation("VERSION_CONFLICT")
            found[ref.key()] = record
            pending.extend(record.source_refs)
        return [found[key] for key in sorted(found, key=lambda key: (key[1], key[0], key[2]))]

    def _lock_records(self, identity, records):
        validities = []
        for record in sorted(records, key=lambda r: (r.ref.id, r.ref.kind, r.ref.key()[2])):
            row = self.repo.reference(identity.household_id, record.ref)
            if row is None or row.content_digest != record.ref.content_digest:
                raise BlockedOperation("UNVERIFIABLE")
            if (
                row.version_key != version_key(row.version)
                or row.version_key != record.ref.key()[2]
            ):
                raise BlockedOperation("VERSION_CONFLICT")
            actual = InternalRecord(ref=record.ref, record=deepcopy(row.payload))
            if [r.model_dump() for r in actual.source_refs] != row.source_refs:
                raise BlockedOperation("VERSION_CONFLICT")
            if actual != record:
                raise BlockedOperation("VERSION_CONFLICT")
            if row.withdrawn_at is not None or row.superseded_at is not None:
                raise BlockedOperation("SOURCE_WITHDRAWN")
            if row.valid_until is not None:
                validities.append(row.valid_until)
        return validities

    def _validate_observation(self, binding):
        row = self.repo.observation(binding)
        if row is None:
            raise BlockedOperation("UNVERIFIABLE")
        items = row.payload.get("items")
        if (
            canonical_digest(row.payload) != row.content_digest
            or row.content_digest != binding.observation_digest
            or row.event_id != binding.event_id
            or row.event_version != binding.event_version
            or row.inference_run_id != binding.inference_run_id
            or not isinstance(items, list)
            or row.item_count != len(items)
            or binding.food_index >= row.item_count
        ):
            raise BlockedOperation("VERSION_CONFLICT")

    def freeze_data_view(
        self,
        identity,
        binding: Binding,
        expected: ExpectedVersions,
        selected_refs: list[ManifestRef],
        policies: Policies,
        operation_id,
    ):
        if len({ref.key() for ref in selected_refs}) != len(selected_refs):
            raise BlockedOperation("VERSION_CONFLICT")
        request_digest = canonical_digest(
            {
                "binding": binding.model_dump(),
                "expected": expected.model_dump(),
                "refs": [r.model_dump() for r in selected_refs],
                "policies": policies.model_dump(),
            }
        )
        replay = self._replay(identity, binding, expected, operation_id, "freeze", request_digest)
        if replay is not None:
            return replay
        _, attempt, _ = self.repo.lock_context(binding, expected)
        frozen_input = FrozenInput.model_validate(attempt.frozen_input)
        if canonical_digest(attempt.frozen_input) != attempt.input_digest:
            raise BlockedOperation("VERSION_CONFLICT")
        decision = self._guard(identity, binding, expected, "analysis:compute")
        self._validate_observation(binding)
        records = self._collect(identity, selected_refs)
        source_deadlines = self._lock_records(identity, records)
        candidates = self._assess(records, attempt.frozen_input)
        now = self.repo.now()
        expires_at = min(
            decision.valid_until,
            attempt.execution_not_after,
            attempt.lease_until,
            *source_deadlines,
        )
        if expires_at <= now:
            raise BlockedOperation("VIEW_EXPIRED")
        groups = [
            [record for record in records if record.ref.kind == kind]
            for kind in ("nutrition_record", "storage_rule", "source_version")
        ]
        manifest_model = InternalManifest(
            binding=binding,
            policies=policies,
            created_at=now,
            expires_at=expires_at,
            nutrition_records=groups[0],
            storage_rules=groups[1],
            source_versions=groups[2],
            references=[record.ref for group in groups for record in group],
        )
        raw_manifest = manifest_model.model_dump(mode="json")
        manifest = read_manifest(raw_manifest, canonical_digest(raw_manifest))
        view_ref = new_id("aview")
        self.repo.stage(
            AnalysisDataView(
                household_id=identity.household_id,
                id=view_ref,
                analysis_attempt_id=binding.analysis_attempt_id,
                revision=0,
                manifest=manifest.original(),
                manifest_digest=manifest.digest(),
                expected=expected.model_dump(mode="json"),
                as_of=frozen_input.as_of,
                frozen_input_digest=canonical_digest(attempt.frozen_input),
                created_at=now,
                expires_at=expires_at,
            )
        )
        receipt = {
            "data_view_ref": view_ref,
            "manifest_digest": manifest.digest(),
            "manifest": manifest.original(),
            "candidates": candidates,
            "eligibility": PublicationState(
                status="unverifiable",
                can_publish=False,
                reason_codes=["PUBLICATION_RECHECK_REQUIRED"],
                view_revision=0,
                authority_revision=decision.authority_revision,
                checked_at=now,
                valid_until=expires_at,
            ).model_dump(mode="json"),
            "idempotent_hit": False,
        }
        receipt_ref = self.repo.save_receipt(
            identity, operation_id, "freeze", request_digest, receipt
        )
        return {**receipt, "receipt_ref": receipt_ref}

    def _load_view(self, identity, view_ref, expected_digest):
        row = self.repo.view(identity.household_id, view_ref)
        if row is None or row.manifest_digest != expected_digest:
            raise BlockedOperation("SCOPE_MISMATCH")
        manifest = read_manifest(deepcopy(row.manifest), expected_digest)
        if (
            manifest.digest() != expected_digest
            or manifest.binding.household_id != identity.household_id
        ):
            raise BlockedOperation("VERSION_CONFLICT")
        return row, manifest

    def get_data_view(self, identity, view_ref, expected_digest):
        row, manifest = self._load_view(identity, view_ref, expected_digest)
        expected = ExpectedVersions.model_validate(row.expected)
        self.repo.lock_home(identity.household_id)
        self.repo.lock_context(manifest.binding, expected)
        self._guard(identity, manifest.binding, expected, "analysis:read")
        # Reading raw historical manifest is authorized separately; no fallback to latest.
        try:
            decision = self._guard(identity, manifest.binding, expected, "analysis:publish")
            if manifest.schema_version == "analysis-data-view-v1":
                raise BlockedOperation("V1_REQUIRES_A_EXPLICIT_ADAPTER")
            deadlines = self._lock_records(identity, manifest.records)
            now = self.repo.now()
            deadline = min(manifest.expires_at, decision.valid_until, *deadlines)
            if now >= deadline:
                raise BlockedOperation("VIEW_EXPIRED")
            state = PublicationState(
                status="eligible",
                can_publish=True,
                checked_at=now,
                valid_until=deadline,
                view_revision=row.revision,
                authority_revision=decision.authority_revision,
            )
        except BlockedOperation as exc:
            now = self.repo.now()
            status = (
                "expired"
                if "VIEW_EXPIRED" in exc.reason_codes
                else "withdrawn"
                if "SOURCE_WITHDRAWN" in exc.reason_codes
                else "revoked"
                if "AUTH_REVOKED" in exc.reason_codes
                else "unverifiable"
            )
            state = PublicationState(
                status=status,
                can_publish=False,
                reason_codes=list(exc.reason_codes),
                checked_at=now,
                valid_until=manifest.expires_at,
            )
        return {
            "data_view_ref": row.id,
            "manifest_digest": expected_digest,
            "manifest": manifest.original(),
            "eligibility": state.model_dump(mode="json"),
        }

    def _bound_result(self, identity, submission, *, require_live):
        row, manifest = self._load_view(
            identity, submission.data_view_ref, submission.manifest_digest
        )
        if (
            manifest.binding != submission.binding
            or ExpectedVersions.model_validate(row.expected) != submission.expected
            or manifest.policies != submission.policies
            or row.as_of != submission.frozen_input.as_of
            or row.frozen_input_digest
            != canonical_digest(submission.frozen_input.model_dump(mode="json"))
        ):
            raise BlockedOperation("VERSION_CONFLICT")
        if manifest.schema_version == "analysis-data-view-v1":
            raise BlockedOperation("V1_REQUIRES_A_EXPLICIT_ADAPTER")
        available = {r.ref.key(): r for r in manifest.records}
        selected = []
        for ref in submission.selected_refs:
            record = available.get(ref.key())
            if record is None or record.ref != ref:
                raise BlockedOperation("SCOPE_MISMATCH")
            selected.append(record)
        live_deadline = manifest.expires_at
        if require_live:
            deadlines = self._lock_records(identity, manifest.records)
            locked = self.repo.view(identity.household_id, row.id, lock=True)
            if locked is None or locked.manifest_digest != manifest.digest():
                raise BlockedOperation("VERSION_CONFLICT")
            live_deadline = min([manifest.expires_at, *deadlines])
            if self.repo.now() >= live_deadline:
                raise BlockedOperation("VIEW_EXPIRED")
            # Explicit IDs still require applicability assessment in the frozen scope.
            assessments = self._assess(selected, submission.frozen_input.model_dump(mode="json"))
            if any(c["eligibility"] != "eligible" for c in assessments):
                raise BlockedOperation("CONFIRMATION_REQUIRED")
        return row, manifest, live_deadline

    def _save_result(self, identity, submission, action, receipt):
        ref = new_id("ares")
        self.repo.stage(
            AnalysisResult(
                household_id=identity.household_id,
                id=ref,
                analysis_attempt_id=submission.binding.analysis_attempt_id,
                data_view_ref=submission.data_view_ref,
                request_digest=submission.request_digest(),
                payload_digest=submission.payload_digest,
                snapshot=submission.snapshot_payload(),
            )
        )
        receipt["result_ref"] = ref
        return ref

    def read_analysis_snapshot(self, identity, result_ref, *, read_authority=None):
        if not isinstance(read_authority, ExpectedVersions):
            raise BlockedOperation("UNVERIFIABLE")
        self.repo.lock_home(identity.household_id)
        row = self.repo.result(identity.household_id, result_ref)
        if row is None or row.household_id != identity.household_id:
            raise BlockedOperation("SCOPE_MISMATCH")
        submission = ResultSubmission.model_validate(deepcopy(row.snapshot))
        self._guard(identity, submission.binding, read_authority, "analysis:read")
        if (
            submission.request_digest() != row.request_digest
            or submission.payload_digest != row.payload_digest
            or submission.binding.analysis_attempt_id != row.analysis_attempt_id
            or submission.data_view_ref != row.data_view_ref
        ):
            raise BlockedOperation("VERSION_CONFLICT")
        return {
            "result_ref": row.id,
            "snapshot": submission.snapshot_payload(),
            "request_digest": row.request_digest,
            "result_digest": row.payload_digest,
            "currentness_checked": False,
        }

    def archive_analysis_result(
        self, identity, submission: ResultSubmission, *, archive_authority=None
    ):
        submission = submission.validated_copy()
        if not isinstance(archive_authority, ExpectedVersions):
            raise BlockedOperation("UNVERIFIABLE")
        request_digest = canonical_digest(
            {
                "submission": submission.snapshot_payload(),
                "archive_authority": archive_authority.model_dump(),
            }
        )
        replay = self._replay(
            identity,
            submission.binding,
            archive_authority,
            submission.operation_id,
            "archive",
            request_digest,
        )
        if replay is not None:
            return replay
        self.repo.lock_context(submission.binding, archive_authority)
        self._guard(identity, submission.binding, archive_authority, "analysis:archive")
        self._validate_observation(submission.binding)
        self._bound_result(identity, submission, require_live=False)
        receipt = {
            "history_status": "archived",
            "published_current": False,
            "unpublished_reason": "ARCHIVE_ONLY",
            "idempotent_hit": False,
        }
        self._save_result(identity, submission, "archive", receipt)
        receipt_ref = self.repo.save_receipt(
            identity, submission.operation_id, "archive", request_digest, receipt
        )
        return {**receipt, "receipt_ref": receipt_ref}

    def publish_analysis_result(self, identity, submission: ResultSubmission):
        submission = submission.validated_copy()
        if submission.example_only:
            raise BlockedOperation("EXAMPLE_CANNOT_PUBLISH")
        complete_task = getattr(self.authority, "complete_task", None)
        if not callable(complete_task):
            raise BlockedOperation("UNVERIFIABLE")
        replay = self._replay(
            identity,
            submission.binding,
            submission.expected,
            submission.operation_id,
            "publish",
            submission.request_digest(),
        )
        if replay is not None:
            return replay
        _, attempt, _ = self.repo.lock_context(submission.binding, submission.expected)
        self._guard(identity, submission.binding, submission.expected, "analysis:publish")
        candidate = submission.effective_candidate()
        if candidate is None or candidate.eligibility != "eligible":
            raise BlockedOperation("CONFIRMATION_REQUIRED")
        has_nutrition = any(
            isinstance(submission.payload.get(name), dict)
            and any(value is not None for value in submission.payload[name].values())
            for name in ("nutrition_per_100g", "nutrition_for_weight", "nutrients")
        )
        if has_nutrition and not any(
            ref.kind == "nutrition_record" for ref in submission.selected_refs
        ):
            raise BlockedOperation("UNVERIFIABLE")
        self._validate_observation(submission.binding)
        if (
            attempt.frozen_input != submission.frozen_input.model_dump(mode="json")
            or canonical_digest(attempt.frozen_input) != attempt.input_digest
        ):
            raise BlockedOperation("VERSION_CONFLICT")
        _, manifest, live_deadline = self._bound_result(identity, submission, require_live=True)
        pointer = self.repo.pointer(submission.binding)
        version = pointer.pointer_version if pointer else 0
        if version != submission.expected_pointer_version:
            raise BlockedOperation("VERSION_CONFLICT")
        # A rechecks current facts/lease/policy registry under the same held locks.
        decision = self._guard(
            identity, submission.binding, submission.expected, "analysis:publish"
        )
        publication_deadline = min(live_deadline, decision.valid_until)
        if self.repo.now() >= publication_deadline:
            raise BlockedOperation("VIEW_EXPIRED")
        receipt = {
            "history_status": "saved",
            "published_current": True,
            "unpublished_reason": None,
            "idempotent_hit": False,
        }
        result_ref = self._save_result(identity, submission, "publish", receipt)
        pointer_version = self.repo.advance_pointer(
            submission.binding,
            submission.expected,
            result_ref,
            version,
            publication_deadline,
        )
        try:
            complete_task(self.repo.db, identity, submission, result_ref)
        except NotImplementedError as exc:
            # The caller must roll back the whole transaction, including staged pointer work.
            raise BlockedOperation("UNVERIFIABLE") from exc
        receipt["current_pointer_version"] = pointer_version
        receipt_ref = self.repo.save_receipt(
            identity, submission.operation_id, "publish", submission.request_digest(), receipt
        )
        return {**receipt, "receipt_ref": receipt_ref}

    def store_authorized_record(self, identity, binding, expected, row):
        """A's fact/observation/authority creation path. Does not manufacture trust states."""
        self.repo.lock_home(identity.household_id)
        if binding.household_id != identity.household_id:
            raise BlockedOperation("SCOPE_MISMATCH")
        verifier = getattr(self.authority, "verify_creation", None)
        if not callable(verifier):
            raise BlockedOperation("UNVERIFIABLE")
        try:
            decision = verifier(self.repo.db, identity, binding, expected, row)
        except NotImplementedError as exc:
            raise BlockedOperation("UNVERIFIABLE") from exc
        self._check_decision(decision, expected, "analysis:create")
        fields = CREATION_FIELDS.get(type(row))
        if fields is None or row.household_id != identity.household_id:
            raise BlockedOperation("SCOPE_MISMATCH")
        if isinstance(row, AnalysisObservation) and (
            row.id != binding.observation_ref
            or row.version != binding.observation_version
            or row.event_id != binding.event_id
            or row.event_version != binding.event_version
            or row.inference_run_id != binding.inference_run_id
            or canonical_digest(row.payload) != row.content_digest
            or row.content_digest != binding.observation_digest
            or not isinstance(row.payload.get("items"), list)
            or row.item_count != len(row.payload["items"])
        ):
            raise BlockedOperation("VERSION_CONFLICT")
        if isinstance(row, (AnalysisItemConfirmation, AnalysisFactEvidence, AnalysisAttempt)):
            if (
                row.observation_ref != binding.observation_ref
                or row.observation_version != binding.observation_version
                or row.food_index != binding.food_index
            ):
                raise BlockedOperation("SCOPE_MISMATCH")
            self._validate_observation(binding)
        if isinstance(row, AnalysisAttempt):
            if (
                row.id != binding.analysis_attempt_id
                or row.task_id != binding.task_id
                or row.subject_user_id != binding.subject_user_id
                or row.input_version != binding.input_version
                or row.confirmation_version != binding.confirmation_version
                or row.execution_generation != expected.execution_generation
                or row.lease_generation != expected.lease_generation
                or row.binding != binding.model_dump(mode="json")
                or canonical_digest(row.frozen_input) != row.input_digest
            ):
                raise BlockedOperation("VERSION_CONFLICT")
            # A matching digest proves integrity, not a valid frozen input structure.
            FrozenInput.model_validate(row.frozen_input)
        if isinstance(row, AnalysisSourceVersion):
            record = InternalRecord(
                ref=ManifestRef(
                    kind=row.kind, id=row.id, version=row.version, content_digest=row.content_digest
                ),
                record=row.payload,
            )
            if (
                row.version_key != version_key(row.version)
                or [ref.model_dump() for ref in record.source_refs] != row.source_refs
            ):
                raise BlockedOperation("VERSION_CONFLICT")
        for field in fields:
            value = getattr(row, field)
            if isinstance(value, (dict, list)):
                validate_json(value)
        return self.repo.append_immutable(row, fields)


def freeze_data_view(db, *args, authority=None, assessor=None, **kwargs):
    return AnalysisDataService(
        Repository(db), authority=authority, assessor=assessor
    ).freeze_data_view(*args, **kwargs)


def get_data_view(db, *args, authority=None, **kwargs):
    return AnalysisDataService(Repository(db), authority=authority).get_data_view(*args, **kwargs)


def publish_analysis_result(db, *args, authority=None, assessor=None, **kwargs):
    return AnalysisDataService(
        Repository(db), authority=authority, assessor=assessor
    ).publish_analysis_result(*args, **kwargs)


def archive_analysis_result(db, *args, authority=None, **kwargs):
    return AnalysisDataService(Repository(db), authority=authority).archive_analysis_result(
        *args, **kwargs
    )


def read_analysis_snapshot(db, *args, authority=None, **kwargs):
    return AnalysisDataService(Repository(db), authority=authority).read_analysis_snapshot(
        *args, **kwargs
    )
