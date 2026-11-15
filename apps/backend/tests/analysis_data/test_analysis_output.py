"""Captured ② outputs; JSON/in-memory roundtrips, NOT PostgreSQL or live authority."""

import json
from copy import deepcopy
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.analysis_data.models import AnalysisResult
from app.analysis_data.schemas import (
    FrozenInput,
    ResultSubmission,
    adapt_publication_request,
    canonical_digest,
)
from app.analysis_data.service import AnalysisDataService, BlockedOperation, ServiceIdentity
from tests.analysis_data.test_service import OfflineAuthority, OfflineRepo


def captured_case(name="partial_nutrition"):
    capture = json.loads(
        (Path(__file__).parent / "fixtures/analysis_output_capture.json").read_text(
            encoding="utf-8"
        )
    )
    assert capture["fixture_only"] is True
    return capture["cases"][name]


@pytest.mark.parametrize("change", ["extra_candidate", "ambiguous", "ineligible"])
def test_unselected_candidates_cannot_be_final_references(change):
    raw = receive(captured_case()).snapshot_payload()
    if change == "extra_candidate":
        manifest = raw["payload"]["input_snapshot"]["manifest"]
        raw["selected_refs"].append(manifest["storage_rules"][0]["ref"])
    else:
        query = raw["payload"]["reference_queries"]["nutrition"]
        if change == "ambiguous":
            query["status"] = "ambiguous"
        else:
            query["candidates"][0]["eligibility"] = "ineligible"
    raw["payload_digest"] = canonical_digest(raw["payload"])
    with pytest.raises(ValidationError):
        ResultSubmission.model_validate(raw)


def test_ambiguous_candidate_history_preserved_without_promoting_selection():
    raw = receive(captured_case()).snapshot_payload()
    output = raw["payload"]
    output["nutrition_candidates"] = [output["nutrition_record_id"]]
    output["nutrition_record_id"] = None
    output["nutrition_for_weight"] = output["nutrition_per_100g"] = None
    output["nutrition_sources"] = []
    output["calculation_versions"] = None
    output["reference_queries"]["nutrition"]["status"] = "ambiguous"
    raw["selected_refs"] = []
    raw["payload_digest"] = canonical_digest(output)
    restored = ResultSubmission.model_validate_json(json.dumps(raw))
    assert restored.payload == output and restored.selected_refs == []
    assert restored.frozen_input.raw_input == raw["frozen_input"]["raw_input"]


def test_unbound_demo_output_is_not_a_production_submission():
    output = captured_case()["result"]
    output["input_snapshot"] = None
    with pytest.raises(ValidationError):
        ResultSubmission.model_validate(output)


@pytest.mark.parametrize("conflict", [False, True])
def test_explicit_input_selection_remains_distinct_from_final_basis(conflict):
    case = captured_case()
    output = case["result"]
    identifier = "different-reference" if conflict else output["nutrition_record_id"]
    context = case["context"]
    context["authority"]["raw_request"]["nutrition_record_id"] = identifier
    context["authority"]["provided_fields"].append("nutrition_record_id")
    context["effective_input"]["nutrition_record_id"] = identifier
    snapshot = output["input_snapshot"]
    snapshot["raw_input"]["nutrition_record_id"] = identifier
    snapshot["provided_fields"].append("nutrition_record_id")
    snapshot["effective_input"]["nutrition_record_id"] = identifier
    if conflict:
        with pytest.raises(ValidationError, match="EXPLICIT_SELECTION_MISMATCH"):
            receive(case)
    else:
        restored = receive(case)
        assert restored.frozen_input.raw_input["nutrition_record_id"] == identifier
        assert restored.payload["nutrition_record_id"] == identifier
        assert restored.selected_refs[0].id == identifier


def receive(case):
    """Only adapt actual output; never select a first candidate or compute nutrition."""
    context, output = case["context"], case["result"]
    view = context["handoff"]["data_view"]
    manifest = view["manifest"]
    verification = context["authority"]["verification"]
    selected = []
    for kind, identifier in (
        ("nutrition_record", output["nutrition_record_id"]),
        ("storage_rule", output["storage_advice"]["rule_id"]),
    ):
        if identifier is not None:
            refs = [
                r for r in manifest["references"] if r["kind"] == kind and r["id"] == identifier
            ]
            assert (
                len(refs) == 1
            )  # This synthetic fixture is unambiguous, not production selection.
            selected.extend(refs)
    snapshot = output["input_snapshot"]
    frozen = FrozenInput(
        **{
            key: snapshot[key]
            for key in ("raw_input", "provided_fields", "effective_input", "as_of")
        },
        raw_provenance="ingress_capture",
    )
    submission = adapt_publication_request(
        {
            "operation_id": "captured-output",
            "binding": manifest["binding"],
            "expected_execution_generation": verification["execution_generation"],
            "expected_lease_generation": verification["lease_generation"],
            "expected_authority_revision": verification["grant_revision"],
            "expected_current_pointer_version": 0,
            "data_view_ref": view["data_view_ref"],
            "manifest_digest": view["manifest_digest"],
            "policies": manifest["policies"],
            "result": output,
            "result_digest": canonical_digest(output),
        },
        handoff=context["handoff"],
        context_snapshot=context["authority"],
        frozen_input=frozen,
        selected_refs=selected,
    )
    raw = submission.snapshot_payload()
    raw["example_only"] = True  # Synthetic verification statements never authorize publication.
    return ResultSubmission.model_validate(raw)


@pytest.fixture
def captured():
    case = captured_case()
    submission = receive(case)
    repo = OfflineRepo(
        case["context"]["handoff"]["data_view"],
        submission.binding,
        submission.expected,
        submission.frozen_input,
    )
    row = repo.views.pop("view")
    row.id = submission.data_view_ref
    repo.views[row.id] = row
    # Reuse the existing state-machine double, only adding historical row lookup.
    repo.result = lambda home, ref: next(
        (
            r
            for r in repo.staged
            if isinstance(r, AnalysisResult) and (r.household_id, r.id) == (home, ref)
        ),
        None,
    )
    authority = OfflineAuthority()
    service = AnalysisDataService(repo, authority=authority)
    identity = ServiceIdentity(submission.binding.household_id, "offline-capture-worker")
    permission = submission.expected.model_copy(update={"authority_ref": "archive-grant"})
    return case, submission, repo, authority, service, identity, permission


def test_actual_output_archive_json_read_roundtrip(captured):
    case, submission, repo, authority, service, identity, permission = captured
    receipt = service.archive_analysis_result(identity, submission, archive_authority=permission)
    assert receipt["history_status"] == "archived" and receipt["published_current"] is False
    row = repo.result(identity.household_id, receipt["result_ref"])
    # JSON serialization only: this is not a database-driver/transaction roundtrip.
    row.snapshot = json.loads(json.dumps(row.snapshot, ensure_ascii=False))
    result = service.read_analysis_snapshot(identity, row.id, read_authority=permission)
    assert result["snapshot"] == submission.snapshot_payload()
    assert result["snapshot"]["payload"] == case["result"]
    assert result["result_digest"] == canonical_digest(case["result"])
    assert result["currentness_checked"] is False
    frozen = result["snapshot"]["frozen_input"]
    assert frozen["raw_input"]["opened"] is None and "opened" not in frozen["provided_fields"]
    assert frozen["raw_input"] != frozen["effective_input"]
    assert frozen["effective_input"]["weight_g"] == "250.00000000"
    output = result["snapshot"]["payload"]
    assert output["nutrition_for_weight"]["fat_g"] == "0.00"
    assert output["nutrition_for_weight"]["fiber_g"] is None
    assert output["calculation_versions"] == submission.policies.model_dump(mode="json")
    manifest = output["input_snapshot"]["manifest"]
    assert len(manifest["source_versions"]) == 2
    assert manifest["references"] == [
        item["ref"]
        for group in ("nutrition_records", "storage_rules", "source_versions")
        for item in manifest[group]
    ]
    assert repo.current is None and authority.completed == 0
    result["snapshot"]["payload"]["nutrition_for_weight"]["fiber_g"] = "0"
    assert row.snapshot["payload"]["nutrition_for_weight"]["fiber_g"] is None
    replay = service.archive_analysis_result(identity, submission, archive_authority=permission)
    assert replay["idempotent_hit"] is True and replay["result_ref"] == row.id
    assert len(repo.staged) == 1


def test_actual_leftover_output_preserves_unexecuted_calculation_and_rejection():
    case = captured_case("leftover_rejection")
    result = receive(case)
    assert result.payload == case["result"]
    assert result.payload["calculation_versions"] is None
    assert result.payload["nutrition_for_weight"] is None
    assert result.payload["leftover_advice"]["decision"] == "do_not_store"
    assert result.payload["leftover_advice"]["sources"]
    assert result.selected_refs == []


@pytest.mark.parametrize(
    "field",
    [
        "raw_input",
        "provided_fields",
        "effective_input",
        "as_of",
        "binding",
        "manifest",
        "calculation_versions",
        "query_ref",
    ],
)
def test_actual_output_rejects_inconsistent_embedded_metadata(field):
    raw = receive(captured_case()).snapshot_payload()
    snapshot = raw["payload"]["input_snapshot"]
    if field in {"raw_input", "effective_input"}:
        snapshot[field]["weight_g"] = "1"
    elif field == "provided_fields":
        snapshot[field].append("opened")
    elif field == "as_of":
        snapshot[field] = "2026-11-09T08:01:31Z"
    elif field == "binding":
        snapshot[field]["input_version"] += 1
    elif field == "manifest":
        snapshot[field]["source_versions"][0]["record"]["note"] = "changed"
    elif field == "calculation_versions":
        raw["payload"][field]["display_version"] = "unknown"
    else:
        raw["payload"]["reference_queries"]["nutrition"]["candidates"][0]["ref"]["version"] = "1"
    raw["payload_digest"] = canonical_digest(raw["payload"])
    with pytest.raises(ValidationError):
        ResultSubmission.model_validate(raw)


def test_same_operation_changed_complete_source_dependency_conflicts(captured):
    case, original, repo, _, service, identity, permission = captured
    service.archive_analysis_result(identity, original, archive_authority=permission)
    changed = deepcopy(case)
    view = changed["context"]["handoff"]["data_view"]
    manifest = view["manifest"]
    source = manifest["source_versions"][0]
    previous = deepcopy(source["ref"])
    source["ref"]["version"] = source["record"]["source_version"] = "1"
    source["record"]["note"] = "new synthetic source edition"
    source["ref"]["content_digest"] = canonical_digest(source["record"])
    for group in ("nutrition_records", "storage_rules", "source_versions"):
        for item in manifest[group]:
            for index, dependency in enumerate(item["record"].get("source_refs", [])):
                if dependency == previous:
                    item["record"]["source_refs"][index] = deepcopy(source["ref"])
            item["ref"]["content_digest"] = canonical_digest(item["record"])
    manifest["references"] = [
        deepcopy(i["ref"])
        for group in ("nutrition_records", "storage_rules", "source_versions")
        for i in manifest[group]
    ]
    view["manifest_digest"] = canonical_digest(manifest)
    view["data_view_ref"] = "new-frozen-view"
    output = changed["result"]
    output["input_snapshot"]["data_view"] = deepcopy(view)
    output["input_snapshot"]["manifest"] = deepcopy(manifest)
    for query in output["reference_queries"].values():
        for candidate in query["candidates"]:
            candidate["ref"] = deepcopy(
                next(
                    r
                    for r in manifest["references"]
                    if (r["kind"], r["id"]) == (candidate["ref"]["kind"], candidate["ref"]["id"])
                )
            )
    coherent = receive(changed)  # Validate the new closure, not a deliberately broken digest.
    with pytest.raises(BlockedOperation, match="IDEMPOTENCY_CONFLICT"):
        service.archive_analysis_result(identity, coherent, archive_authority=permission)
    assert len(repo.staged) == 1 and repo.current is None


def test_actual_output_changed_fiber_null_to_zero_conflicts(captured):
    _, original, repo, _, service, identity, permission = captured
    service.archive_analysis_result(identity, original, archive_authority=permission)
    raw = original.snapshot_payload()
    raw["payload"]["nutrition_for_weight"]["fiber_g"] = "0.00"
    raw["payload_digest"] = canonical_digest(raw["payload"])
    changed = ResultSubmission.model_validate(raw)
    with pytest.raises(BlockedOperation, match="IDEMPOTENCY_CONFLICT"):
        service.archive_analysis_result(identity, changed, archive_authority=permission)
    assert len(repo.staged) == 1 and repo.current is None


@pytest.mark.parametrize("change", ["selected", "queries", "candidate"])
def test_actual_output_reference_metadata_cannot_be_incomplete(change):
    raw = receive(captured_case()).snapshot_payload()
    if change == "selected":
        raw["selected_refs"] = []
    elif change == "queries":
        raw["payload"]["reference_queries"] = None
    else:
        raw["payload"]["reference_queries"]["nutrition"]["candidates"] = [None]
    raw["payload_digest"] = canonical_digest(raw["payload"])
    with pytest.raises(ValidationError):
        ResultSubmission.model_validate(raw)


@pytest.mark.parametrize("change", ["digest", "attempt", "view", "payload", "home"])
def test_historical_read_rejects_corrupt_or_cross_scope_row(captured, change):
    _, submission, repo, _, service, identity, permission = captured
    receipt = service.archive_analysis_result(identity, submission, archive_authority=permission)
    row = repo.result(identity.household_id, receipt["result_ref"])
    if change == "digest":
        row.request_digest = "0" * 64
    elif change == "attempt":
        row.analysis_attempt_id = "other"
    elif change == "view":
        row.data_view_ref = "other"
    elif change == "payload":
        row.snapshot["payload"]["status"] = "changed"
    else:
        row.household_id = "other"
    with pytest.raises((BlockedOperation, ValidationError)):
        service.read_analysis_snapshot(identity, row.id, read_authority=permission)


def test_embedded_verified_statements_never_authorize_historical_read(captured):
    _, submission, repo, _, service, identity, permission = captured
    receipt = service.archive_analysis_result(identity, submission, archive_authority=permission)
    ref = receipt["result_ref"]
    with pytest.raises(BlockedOperation, match="UNVERIFIABLE"):
        service.read_analysis_snapshot(identity, ref)
    with pytest.raises(BlockedOperation, match="UNVERIFIABLE"):
        AnalysisDataService(repo).read_analysis_snapshot(identity, ref, read_authority=permission)
    with pytest.raises(BlockedOperation, match="EXAMPLE_CANNOT_PUBLISH"):
        service.publish_analysis_result(identity, submission)
