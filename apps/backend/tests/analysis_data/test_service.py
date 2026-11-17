"""Pure state-machine tests with in-memory doubles; no real SQL/transaction claims."""

from copy import deepcopy
from datetime import datetime
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.analysis_data.models import (
    AnalysisAttempt,
    AnalysisDataView,
    AnalysisObservation,
    AnalysisSourceVersion,
)
from app.analysis_data.schemas import (
    Binding,
    CandidateEligibility,
    ExpectedVersions,
    FrozenInput,
    ManifestRef,
    Policies,
    ResultSubmission,
    canonical_digest,
    version_key,
)
from app.analysis_data.service import (
    AnalysisDataService,
    AuthorityDecision,
    BlockedOperation,
    ServiceIdentity,
)


class OfflineRepo:
    def __init__(self, view, binding, expected, frozen):
        self.db = object()
        self.clock = datetime.fromisoformat("2026-11-09T08:01:00+00:00")
        self.views = {
            "view": SimpleNamespace(
                id="view",
                revision=0,
                manifest=deepcopy(view["manifest"]),
                manifest_digest=view["manifest_digest"],
                expected=expected.model_dump(),
                as_of=frozen.as_of,
                frozen_input_digest=canonical_digest(frozen.model_dump(mode="json")),
            )
        }
        self.receipts, self.staged, self.refs = {}, [], {}
        self.current = None
        self.attempt = SimpleNamespace(
            frozen_input=frozen.model_dump(mode="json"),
            input_digest=canonical_digest(frozen.model_dump(mode="json")),
            execution_not_after=datetime.fromisoformat("2026-11-09T08:05:00+00:00"),
            lease_until=datetime.fromisoformat("2026-11-09T08:02:00+00:00"),
        )
        self.obs = SimpleNamespace(
            payload={"items": [{"name": "示例"}]},
            item_count=1,
            content_digest=binding.observation_digest,
            event_id=binding.event_id,
            event_version=binding.event_version,
            inference_run_id=binding.inference_run_id,
        )
        for group in ("nutrition_records", "storage_rules", "source_versions"):
            for item in view["manifest"][group]:
                ref = ManifestRef.model_validate(item["ref"])
                self.refs[ref.key()] = SimpleNamespace(
                    payload=deepcopy(item["record"]),
                    content_digest=ref.content_digest,
                    version=ref.version,
                    version_key=version_key(ref.version),
                    source_refs=item["record"].get("source_refs", []),
                    withdrawn_at=None,
                    superseded_at=None,
                    valid_until=None,
                )

    def now(self):
        return self.clock

    def lock_home(self, household_id):
        pass

    def receipt(self, identity, operation_id, action):
        return self.receipts.get((operation_id, action))

    def lock_context(self, binding, expected):
        return object(), self.attempt, object()

    def view(self, household, ref, *, lock=False):
        return self.views.get(ref)

    def reference(self, household, ref, *, lock=True):
        return self.refs.get(ref.key())

    def observation(self, binding):
        return self.obs

    def stage(self, row):
        self.staged.append(row)
        if isinstance(row, AnalysisDataView):
            self.views[row.id] = row

    def save_receipt(self, identity, operation_id, action, digest, receipt):
        row = SimpleNamespace(
            id=f"receipt_{len(self.receipts)}",
            request_digest=digest,
            original_receipt=deepcopy(receipt),
        )
        self.receipts[(operation_id, action)] = row
        return row.id

    def pointer(self, binding):
        return self.current

    def advance_pointer(self, binding, expected, result_ref, version, valid_until):
        self.current = SimpleNamespace(pointer_version=version + 1, result_ref=result_ref)
        return version + 1


class OfflineAuthority:
    """Explicit test double, never imported by product code."""

    def __init__(self):
        self.denied = {}
        self.completed = 0

    def verify(self, db, identity, binding, expected, purpose):
        reasons = self.denied.get(purpose, ())
        return AuthorityDecision(
            not reasons,
            reasons,
            datetime.fromisoformat("2026-11-09T08:10:00+00:00"),
            authority_revision=expected.authority_revision,
        )

    def complete_task(self, *args):
        self.completed += 1


class OfflineAssessor:
    def __init__(self):
        self.status = "eligible"

    def assess(self, record, frozen):
        return CandidateEligibility(
            eligibility=self.status,
            missing_fields=["weight_g"] if self.status == "needs_input" else [],
            assessment_version="offline-assessor-test-double",
        )


@pytest.fixture
def setup(view_v2):
    raw = view_v2["manifest"]
    raw["binding"]["observation_digest"] = canonical_digest({"items": [{"name": "示例"}]})
    view_v2["manifest_digest"] = canonical_digest(raw)
    binding = Binding.model_validate(raw["binding"])
    expected = ExpectedVersions(
        execution_generation=2, lease_generation=3, authority_ref="grant", authority_revision=6
    )
    frozen = FrozenInput(
        raw_input={"weight_g": "250.00000000", "opened": None},
        provided_fields=["weight_g"],
        effective_input={"weight_g": "250.00000000", "opened": None},
        as_of="2026-11-09T08:00:00Z",
        raw_provenance="ingress_capture",
    )
    payload = {
        "candidate": {"eligibility": "eligible", "missing_fields": []},
        "status": "ready",
        "nutrition_for_weight": {"energy_kcal": "62.50", "fiber_g": None},
        "rag": {"citations": [{"score": 0.75}]},
    }
    submission = ResultSubmission(
        operation_id="publish_op",
        binding=binding,
        expected=expected,
        data_view_ref="view",
        manifest_digest=view_v2["manifest_digest"],
        policies=Policies.model_validate(raw["policies"]),
        frozen_input=frozen,
        selected_refs=[ManifestRef.model_validate(raw["references"][0])],
        payload=payload,
        payload_digest=canonical_digest(payload),
        expected_pointer_version=0,
    )
    repo = OfflineRepo(view_v2, binding, expected, frozen)
    authority, assessor = OfflineAuthority(), OfflineAssessor()
    service = AnalysisDataService(repo, authority=authority, assessor=assessor)
    return SimpleNamespace(
        repo=repo,
        authority=authority,
        assessor=assessor,
        service=service,
        identity=ServiceIdentity(binding.household_id, "service"),
        request=submission,
    )


def test_no_authority_implementation_never_manufactures_verified_state(setup):
    service = AnalysisDataService(setup.repo)
    with pytest.raises(BlockedOperation, match="UNVERIFIABLE"):
        service.publish_analysis_result(setup.identity, setup.request)
    assert setup.repo.staged == []


def test_publication_and_idempotent_replay_do_not_republish(setup):
    receipt = setup.service.publish_analysis_result(setup.identity, setup.request)
    assert receipt["published_current"] is True
    assert setup.authority.completed == 1
    setup.authority.denied["analysis:publish"] = ("STALE_GENERATION",)
    replay = setup.service.publish_analysis_result(setup.identity, setup.request)
    assert replay["result_ref"] == receipt["result_ref"]
    assert replay["published_current"] is True  # Original operation fact, NOT current validity.
    assert replay["idempotent_hit"] is True
    assert setup.authority.completed == 1


@pytest.mark.parametrize("change", ["result", "policy", "reference", "provided_fields"])
def test_same_operation_different_complete_content_conflicts(setup, change):
    setup.service.publish_analysis_result(setup.identity, setup.request)
    raw = setup.request.model_dump(mode="json")
    if change == "result":
        raw["payload"]["nutrition_for_weight"]["fiber_g"] = "0"
        raw["payload_digest"] = canonical_digest(raw["payload"])
    elif change == "policy":
        raw["policies"] = {
            "calculation_version": "t06-decimal28-v1",
            "rounding_version": "t06-4dp-half-even-v1",
            "display_version": "t06-display-4dp-v1",
        }
    elif change == "reference":
        raw["selected_refs"][0]["version"] = "1"
    else:
        raw["frozen_input"]["provided_fields"].append("opened")
    changed = ResultSubmission.model_validate(raw)
    with pytest.raises(BlockedOperation, match="IDEMPOTENCY_CONFLICT"):
        setup.service.publish_analysis_result(setup.identity, changed)


@pytest.mark.parametrize(
    "reason",
    ["STALE_GENERATION", "AUTH_REVOKED", "VERSION_CONFLICT", "LEASE_EXPIRED", "UNVERIFIABLE"],
)
def test_authority_blockers_prevent_publication(setup, reason):
    setup.authority.denied["analysis:publish"] = (reason,)
    with pytest.raises(BlockedOperation, match=reason):
        setup.service.publish_analysis_result(setup.identity, setup.request)
    assert setup.repo.staged == []


@pytest.mark.parametrize("status", ["needs_input", "ineligible"])
def test_explicit_reference_id_still_requires_applicability(setup, status):
    setup.assessor.status = status
    with pytest.raises(BlockedOperation, match="CONFIRMATION_REQUIRED"):
        setup.service.publish_analysis_result(setup.identity, setup.request)
    assert setup.repo.staged == []


@pytest.mark.parametrize(
    "mutation",
    [
        {"missing_fields": ["weight_g"]},
        {"assessment_version": ""},
        {"eligibility": "unknown"},
    ],
)
def test_mutated_assessment_cannot_authorize_publication(setup, mutation):
    value = CandidateEligibility(eligibility="eligible", assessment_version="test")
    value = value.model_copy(update=mutation)  # Pydantic copy updates do not validate.
    setup.assessor.assess = lambda *args: value
    with pytest.raises(BlockedOperation, match="UNVERIFIABLE"):
        setup.service.publish_analysis_result(setup.identity, setup.request)
    assert setup.repo.staged == [] and setup.repo.current is None
    assert setup.authority.completed == 0


@pytest.mark.parametrize("absent", [True, False])
def test_missing_assessor_method_blocks_explicitly(setup, absent):
    def reserved(*args):
        raise NotImplementedError("not wired")

    setup.service.assessor = SimpleNamespace() if absent else SimpleNamespace(assess=reserved)
    with pytest.raises(BlockedOperation, match="UNVERIFIABLE"):
        setup.service.publish_analysis_result(setup.identity, setup.request)
    assert setup.repo.staged == [] and setup.authority.completed == 0


def enable_creation_double(setup):
    setup.authority.verify_creation = lambda db, identity, binding, expected, row: (
        setup.authority.verify(db, identity, binding, expected, "analysis:create")
    )
    setup.repo.append_immutable = lambda row, fields: setup.repo.stage(row) or row


@pytest.mark.parametrize("field", [None, "event_id", "event_version", "inference_run_id"])
def test_observation_creation_checks_event_binding_before_staging(setup, field):
    enable_creation_double(setup)
    binding = setup.request.binding
    row = AnalysisObservation(
        household_id=binding.household_id,
        id=binding.observation_ref,
        version=binding.observation_version,
        event_id=binding.event_id,
        event_version=binding.event_version,
        inference_run_id=binding.inference_run_id,
        content_digest=binding.observation_digest,
        item_count=1,
        payload={"items": [{"name": "示例"}]},
    )
    if field is not None:
        setattr(row, field, binding.event_version + 1 if field == "event_version" else "other")
        with pytest.raises(BlockedOperation, match="VERSION_CONFLICT"):
            setup.service.store_authorized_record(
                setup.identity, binding, setup.request.expected, row
            )
        assert setup.repo.staged == []
    else:
        assert (
            setup.service.store_authorized_record(
                setup.identity, binding, setup.request.expected, row
            )
            is row
        )


@pytest.mark.parametrize("mismatch", [False, True])
def test_source_creation_requires_dependency_index_to_match_payload(setup, mismatch):
    enable_creation_double(setup)
    view = setup.repo.views["view"]
    record = view.manifest["nutrition_records"][0]
    ref, payload = record["ref"], deepcopy(record["record"])
    row = AnalysisSourceVersion(
        household_id=setup.identity.household_id,
        id=ref["id"],
        kind=ref["kind"],
        version=ref["version"],
        version_key=version_key(ref["version"]),
        content_digest=ref["content_digest"],
        payload=payload,
        source_refs=[] if mismatch else deepcopy(payload["source_refs"]),
    )
    if mismatch:
        with pytest.raises(BlockedOperation, match="VERSION_CONFLICT"):
            setup.service.store_authorized_record(
                setup.identity, setup.request.binding, setup.request.expected, row
            )
        assert setup.repo.staged == []
    else:
        assert (
            setup.service.store_authorized_record(
                setup.identity, setup.request.binding, setup.request.expected, row
            )
            is row
        )


def test_reference_outside_view_rejected_without_latest_lookup(setup):
    raw = setup.request.model_dump(mode="json")
    raw["selected_refs"][0]["id"] = "outside_manifest"
    with pytest.raises(BlockedOperation, match="SCOPE_MISMATCH"):
        setup.service.publish_analysis_result(setup.identity, ResultSubmission.model_validate(raw))


def test_withdrawal_blocks_view_and_publish_without_modifying_manifest(setup):
    old = deepcopy(setup.repo.views["view"].manifest)
    source = next(row for key, row in setup.repo.refs.items() if key[0] == "source_version")
    source.withdrawn_at = setup.repo.clock
    result = setup.service.get_data_view(setup.identity, "view", setup.request.manifest_digest)
    assert result["eligibility"]["status"] == "withdrawn"
    assert result["eligibility"]["can_publish"] is False
    assert result["manifest"] == old
    with pytest.raises(BlockedOperation, match="SOURCE_WITHDRAWN"):
        setup.service.publish_analysis_result(setup.identity, setup.request)


def test_archive_has_independent_permission_and_never_updates_pointer(setup):
    setup.authority.denied["analysis:publish"] = ("AUTH_REVOKED",)
    grant = setup.request.expected.model_copy(update={"authority_ref": "archive_grant"})
    receipt = setup.service.archive_analysis_result(
        setup.identity, setup.request, archive_authority=grant
    )
    assert receipt["history_status"] == "archived"
    assert receipt["published_current"] is False
    assert setup.repo.current is None
    assert setup.authority.completed == 0


def test_archive_does_not_use_publish_grant_implicitly(setup):
    with pytest.raises(BlockedOperation, match="UNVERIFIABLE"):
        setup.service.archive_analysis_result(setup.identity, setup.request)
    assert setup.repo.staged == []


def test_freeze_covers_sources_and_keeps_candidate_and_view_eligibility_separate(setup):
    request = setup.request
    setup.assessor.status = "needs_input"
    receipt = setup.service.freeze_data_view(
        setup.identity,
        request.binding,
        request.expected,
        request.selected_refs,
        request.policies,
        "freeze_op",
    )
    assert receipt["manifest"]["schema_version"] == "analysis-data-view-v2"
    assert receipt["manifest"]["source_versions"]
    assert receipt["candidates"][0]["eligibility"] == "needs_input"
    assert isinstance(receipt["eligibility"], dict)
    assert receipt["eligibility"]["can_publish"] is False
    ref = receipt["data_view_ref"]
    before = deepcopy(setup.repo.views[ref].manifest)
    setup.repo.refs.clear()
    assert setup.repo.views[ref].manifest == before


def test_replay_still_requires_current_read_permission(setup):
    setup.service.publish_analysis_result(setup.identity, setup.request)
    setup.authority.denied["analysis:read"] = ("SCOPE_MISMATCH",)
    with pytest.raises(BlockedOperation, match="SCOPE_MISMATCH"):
        setup.service.publish_analysis_result(setup.identity, setup.request)


def test_old_lease_expiry_does_not_silently_create_a_new_view(setup):
    setup.repo.clock = datetime.fromisoformat("2026-11-09T08:03:00+00:00")
    with pytest.raises(BlockedOperation, match="VIEW_EXPIRED"):
        setup.service.publish_analysis_result(setup.identity, setup.request)
    assert list(setup.repo.views) == ["view"]
    assert setup.repo.staged == []


def test_wrong_food_index_cannot_attach_result_to_another_observed_item(setup):
    raw = setup.request.model_dump(mode="json")
    raw["binding"]["food_index"] = 1
    with pytest.raises(BlockedOperation, match="VERSION_CONFLICT"):
        setup.service.publish_analysis_result(setup.identity, ResultSubmission.model_validate(raw))
    assert setup.repo.staged == []


def test_candidate_needs_input_blocks_even_if_view_and_reference_are_eligible(setup):
    raw = setup.request.model_dump(mode="json")
    raw["payload"]["candidate"] = {"eligibility": "needs_input", "missing_fields": ["weight_g"]}
    raw["payload_digest"] = canonical_digest(raw["payload"])
    with pytest.raises(BlockedOperation, match="CONFIRMATION_REQUIRED"):
        setup.service.publish_analysis_result(setup.identity, ResultSubmission.model_validate(raw))
    assert setup.repo.staged == []


def test_numeric_result_without_selected_nutrition_reference_is_not_publishable(setup):
    raw = setup.request.model_dump(mode="json")
    raw["selected_refs"] = []
    with pytest.raises(BlockedOperation, match="UNVERIFIABLE"):
        setup.service.publish_analysis_result(setup.identity, ResultSubmission.model_validate(raw))


def test_boolean_nutrient_is_not_a_real_zero(setup):
    raw = setup.request.model_dump(mode="json")
    raw["payload"]["nutrition_for_weight"]["fiber_g"] = False
    raw["payload_digest"] = canonical_digest(raw["payload"])
    with pytest.raises(ValidationError):
        ResultSubmission.model_validate(raw)


def test_live_data_view_matches_public_dto_and_uses_actual_verified_revision(setup):
    from fridge_bridge.analysis import AnalysisDataView

    view = setup.service.get_data_view(setup.identity, "view", setup.request.manifest_digest)
    public = AnalysisDataView.model_validate(view)
    assert public.eligibility.authority_revision == setup.request.expected.authority_revision
    assert public.eligibility.can_publish is True


def test_missing_authoritative_revision_is_not_filled_from_expected_input(setup):
    setup.authority.verify = lambda *args: AuthorityDecision(
        True, (), datetime.fromisoformat("2026-11-09T08:10:00+00:00")
    )
    with pytest.raises(BlockedOperation, match="UNVERIFIABLE"):
        setup.service.publish_analysis_result(setup.identity, setup.request)
    assert setup.repo.staged == []


def test_changed_authority_revision_blocks_even_if_adapter_returns_allowed(setup):
    setup.authority.verify = lambda *args: AuthorityDecision(
        True,
        (),
        datetime.fromisoformat("2026-11-09T08:10:00+00:00"),
        authority_revision=setup.request.expected.authority_revision + 1,
    )
    with pytest.raises(BlockedOperation, match="VERSION_CONFLICT"):
        setup.service.publish_analysis_result(setup.identity, setup.request)
    assert setup.repo.staged == []


@pytest.mark.parametrize(
    "candidate",
    [
        {"eligibility": "eligible", "missing_fields": ["weight_g"]},
        {"eligibility": "needs_input", "missing_fields": []},
        {"eligibility": "needs_input", "missing_fields": ["weight_g", "weight_g"]},
        {"eligibility": "eligible", "missing_fields": ["/weight_g"]},
    ],
)
def test_nested_candidate_uses_full_public_validation(setup, candidate):
    raw = setup.request.snapshot_payload()
    raw["payload"]["candidate"] = candidate
    raw["payload_digest"] = canonical_digest(raw["payload"])
    with pytest.raises(ValidationError):
        ResultSubmission.model_validate(raw)


def test_mutating_validated_result_cannot_bypass_revalidation(setup):
    setup.request.payload["candidate"]["missing_fields"] = ["weight_g"]
    with pytest.raises(ValidationError):
        setup.service.publish_analysis_result(setup.identity, setup.request)
    assert setup.repo.staged == []


def test_new_optional_metadata_does_not_change_legacy_request_digest(setup):
    legacy = setup.request.model_dump(mode="json")
    for field in ("candidate", "field_evidence", "example_only"):
        legacy.pop(field)
    assert setup.request.request_digest() == canonical_digest(legacy)
    assert setup.request.validated_copy().snapshot_payload() == legacy


def test_separate_candidate_keeps_result_body_and_digest_unchanged(setup):
    from fridge_bridge.analysis import AnalysisCandidate

    raw = setup.request.snapshot_payload()
    raw["payload"].pop("candidate")
    raw["payload_digest"] = canonical_digest(raw["payload"])
    raw["candidate"] = AnalysisCandidate(
        binding=setup.request.binding, eligibility="eligible", missing_fields=[]
    ).model_dump(mode="json")
    request = ResultSubmission.model_validate(raw)
    setup.service.publish_analysis_result(setup.identity, request)
    stored = setup.repo.staged[0].snapshot
    assert "candidate" not in stored["payload"]
    assert stored["payload_digest"] == canonical_digest(raw["payload"])
    assert stored["candidate"]["eligibility"] == "eligible"


def test_example_payload_never_publishes_even_with_allowing_test_authority(setup):
    raw = setup.request.snapshot_payload()
    raw["example_only"] = True
    with pytest.raises(BlockedOperation, match="EXAMPLE_CANNOT_PUBLISH"):
        setup.service.publish_analysis_result(setup.identity, ResultSubmission.model_validate(raw))
    assert setup.repo.staged == []


@pytest.mark.parametrize("authority", [object(), SimpleNamespace(verify=None, complete_task=None)])
def test_missing_authority_methods_block_explicitly(setup, authority):
    setup.service.authority = authority
    with pytest.raises(BlockedOperation, match="UNVERIFIABLE"):
        setup.service.publish_analysis_result(setup.identity, setup.request)
    assert setup.repo.staged == []


def test_not_implemented_verification_is_not_treated_as_passed(setup):
    def pending(*args):
        raise NotImplementedError

    setup.authority.verify = pending
    with pytest.raises(BlockedOperation, match="UNVERIFIABLE"):
        setup.service.publish_analysis_result(setup.identity, setup.request)
    assert setup.repo.staged == []


@pytest.mark.parametrize(
    "field",
    [
        None,
        "id",
        "task_id",
        "subject_user_id",
        "input_version",
        "confirmation_version",
        "execution_generation",
        "lease_generation",
        "frozen_input",
    ],
)
def test_attempt_creation_reconciles_snapshot_with_structured_fields(setup, field):
    enable_creation_double(setup)
    binding, expected = setup.request.binding, setup.request.expected
    frozen = setup.request.frozen_input.model_dump(mode="json")
    row = AnalysisAttempt(
        household_id=binding.household_id,
        id=binding.analysis_attempt_id,
        task_id=binding.task_id,
        subject_user_id=binding.subject_user_id,
        observation_ref=binding.observation_ref,
        observation_version=binding.observation_version,
        food_index=binding.food_index,
        input_version=binding.input_version,
        confirmation_version=binding.confirmation_version,
        execution_generation=expected.execution_generation,
        lease_generation=expected.lease_generation,
        lease_until=setup.repo.attempt.lease_until,
        execution_not_after=setup.repo.attempt.execution_not_after,
        state="active",
        binding=binding.model_dump(mode="json"),
        frozen_input=frozen,
        input_digest=canonical_digest(frozen),
    )
    if field is None:
        assert setup.service.store_authorized_record(setup.identity, binding, expected, row) is row
        return
    if field == "frozen_input":
        row.frozen_input["provided_fields"] = ["absent"]
        row.input_digest = canonical_digest(row.frozen_input)
    else:
        value = getattr(row, field)
        setattr(row, field, value + 1 if isinstance(value, int) else "other")
    with pytest.raises((BlockedOperation, ValidationError)):
        setup.service.store_authorized_record(setup.identity, binding, expected, row)
    assert setup.repo.staged == []


@pytest.mark.parametrize("deadline", [None, datetime(2026, 11, 9, 8, 10)])
def test_unknown_or_naive_authority_deadline_blocks(setup, deadline):
    setup.authority.verify = lambda *args: AuthorityDecision(
        True, (), deadline, authority_revision=6
    )
    with pytest.raises(BlockedOperation, match="UNVERIFIABLE"):
        setup.service.publish_analysis_result(setup.identity, setup.request)
    assert setup.repo.staged == []


@pytest.mark.parametrize("expires_during_assessment", [False, True])
def test_shortened_source_deadline_survives_assessment_and_guards_pointer(
    setup, expires_during_assessment
):
    """Synthetic authority/clock only; does not establish database concurrency correctness."""
    deadline = datetime.fromisoformat("2026-11-09T08:01:01+00:00")
    source = next(row for key, row in setup.repo.refs.items() if key[0] == "source_version")
    source.valid_until = deadline  # Shortened after the immutable view was frozen.
    original_pointer = SimpleNamespace(pointer_version=1, result_ref="previous-result")
    setup.repo.current = original_pointer
    setup.request.expected_pointer_version = 1
    assess = setup.assessor.assess

    def delayed_assessment(*args):
        result = assess(*args)
        if expires_during_assessment:
            setup.repo.clock = datetime.fromisoformat("2026-11-09T08:01:02+00:00")
        return result

    setup.assessor.assess = delayed_assessment
    advance = setup.repo.advance_pointer
    deadlines = []

    def recorded_advance(*args):
        deadlines.append(args[-1])
        return advance(*args)

    setup.repo.advance_pointer = recorded_advance
    if expires_during_assessment:
        with pytest.raises(BlockedOperation, match="VIEW_EXPIRED"):
            setup.service.publish_analysis_result(setup.identity, setup.request)
        assert setup.repo.current is original_pointer
        assert setup.repo.staged == [] and setup.authority.completed == 0
        assert deadlines == []
    else:
        setup.service.publish_analysis_result(setup.identity, setup.request)
        assert deadlines == [deadline]  # Clock guard must also reach the SQL boundary.


def test_archive_receipt_failure_never_moves_existing_current_pointer(setup):
    original = SimpleNamespace(pointer_version=7, result_ref="previous-result")
    setup.repo.current = original

    def failed_receipt(*args):
        raise RuntimeError("synthetic receipt storage failure")

    setup.repo.save_receipt = failed_receipt
    with pytest.raises(RuntimeError, match="synthetic receipt storage failure"):
        setup.service.archive_analysis_result(
            setup.identity, setup.request, archive_authority=setup.request.expected
        )
    assert setup.repo.current is original and setup.authority.completed == 0
    # The result was staged; the real caller MUST roll back the complete transaction.
    # This double does not simulate rollback or prove atomic persistence.
    assert len(setup.repo.staged) == 1
