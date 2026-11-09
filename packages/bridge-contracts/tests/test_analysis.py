"""Offline regressions for frozen analysis fields, provenance and publication bindings."""

import json
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fridge_bridge.analysis import (
    ANALYSIS_MODELS,
    AnalysisAuthorityContext,
    AnalysisDataView,
    AnalysisHandoff,
    AnalysisManifestV1,
    AnalysisPublicationReceipt,
    AnalysisPublicationRequest,
    RecordReference,
    capture_provided_fields,
    explicit_field_conflicts,
    reference_key,
    validate_analysis_publication,
)
from fridge_bridge.contracts import digest
from pydantic import ValidationError

PACKAGE = Path(__file__).resolve().parents[1]
FIXTURE = json.loads((PACKAGE / "fixtures/analysis_v1.json").read_text(encoding="utf-8"))
NOW = datetime(2026, 11, 9, 8, 1, 30, tzinfo=UTC)


@pytest.fixture
def publication():
    authority = deepcopy(FIXTURE["authority"])
    handoff = deepcopy(FIXTURE["handoff"])
    authority["example_only"] = False
    handoff["example_only"] = False
    handoff["candidate"].update(eligibility="eligible", missing_fields=[])
    handoff["data_view"]["eligibility"].update(
        status="eligible", can_publish=True, reason_codes=[], authority_revision=6
    )
    return {
        "request": AnalysisPublicationRequest.model_validate(FIXTURE["publication_request"]),
        "handoff": AnalysisHandoff.model_validate(handoff),
        "authority": AnalysisAuthorityContext.model_validate(authority),
        "current_pointer_version": 3,
        "now": NOW,
    }


def test_committed_schema_bundle_matches_models():
    schema = json.loads((PACKAGE / "schemas/analysis_v1.json").read_text(encoding="utf-8"))
    assert schema == {
        "schema_version": "analysis-contracts-v1",
        "models": {name: model.model_json_schema() for name, model in ANALYSIS_MODELS.items()},
    }


def test_documented_examples_roundtrip_without_changing_hashes():
    for key, model in (
        ("authority", AnalysisAuthorityContext),
        ("handoff", AnalysisHandoff),
        ("legacy_view", AnalysisDataView),
        ("publication_request", AnalysisPublicationRequest),
        ("publication_receipt", AnalysisPublicationReceipt),
    ):
        value = model.model_validate(FIXTURE[key])
        assert model.model_validate_json(value.model_dump_json()) == value


def test_legacy_manifest_is_read_without_rewriting_timestamps_or_defaults():
    raw = deepcopy(FIXTURE["legacy_view"])
    raw["manifest"]["created_at"] = "2026-11-09T08:00:00.000000+00:00"
    raw["manifest_digest"] = digest(raw["manifest"])
    view = AnalysisDataView.model_validate(raw)
    assert isinstance(view.manifest, AnalysisManifestV1)
    assert view.manifest.model_dump(mode="json") == raw["manifest"]
    assert digest(view.manifest.model_dump(mode="json")) == raw["manifest_digest"]


def test_candidate_and_view_eligibility_are_independent(publication):
    raw = publication["handoff"].model_dump(mode="json")
    raw["candidate"].update(eligibility="needs_input", missing_fields=["weight_g"])
    value = AnalysisHandoff.model_validate(raw)
    assert value.candidate.eligibility == "needs_input"
    assert value.data_view.eligibility.status == "eligible"
    publication["handoff"] = value
    with pytest.raises(ValueError, match="CONFIRMATION_REQUIRED"):
        validate_analysis_publication(**publication)


@pytest.mark.parametrize("field", ["candidate", "data_view"])
def test_eligibility_paths_cannot_exchange_enum_and_object(field):
    raw = deepcopy(FIXTURE["handoff"])
    raw[field]["eligibility"] = "eligible" if field == "data_view" else {"status": "eligible"}
    with pytest.raises(ValidationError):
        AnalysisHandoff.model_validate(raw)


@pytest.mark.parametrize(
    "status,flag,reasons",
    [
        ("eligible", False, []),
        ("revoked", True, ["AUTH_REVOKED"]),
        ("withdrawn", False, []),
        ("eligible", True, ["SOURCE_WITHDRAWN"]),
    ],
)
def test_view_status_and_boolean_cannot_disagree(status, flag, reasons):
    raw = deepcopy(FIXTURE["handoff"])
    raw["data_view"]["eligibility"].update(status=status, can_publish=flag, reason_codes=reasons)
    with pytest.raises(ValidationError):
        AnalysisHandoff.model_validate(raw)


def test_live_eligibility_changes_do_not_change_manifest_hash():
    raw = deepcopy(FIXTURE["handoff"])
    before = raw["data_view"]["manifest_digest"]
    raw["data_view"]["eligibility"].update(status="withdrawn", reason_codes=["SOURCE_WITHDRAWN"])
    value = AnalysisHandoff.model_validate(raw)
    assert value.data_view.manifest_digest == before


def test_eligibility_check_cannot_predate_view_creation():
    raw = deepcopy(FIXTURE["handoff"])
    raw["data_view"]["eligibility"]["checked_at"] = "2026-11-09T07:59:00Z"
    with pytest.raises(ValidationError, match="VIEW_CHECK_PRECEDES_CREATION"):
        AnalysisHandoff.model_validate(raw)


def test_group_kind_is_checked_even_when_record_itself_is_valid():
    raw = deepcopy(FIXTURE["handoff"])
    manifest = raw["data_view"]["manifest"]
    manifest["nutrition_records"] = [deepcopy(manifest["source_versions"][0])]
    with pytest.raises(ValidationError, match="MANIFEST_GROUP_MISMATCH"):
        AnalysisHandoff.model_validate(raw)


@pytest.mark.parametrize("value", [True, 25.0, float("nan"), float("inf")])
def test_numeric_conversion_cannot_replace_original_nutrient_strings(value):
    raw = deepcopy(FIXTURE["handoff"])
    record = raw["data_view"]["manifest"]["nutrition_records"][0]
    record["record"]["nutrients"]["energy_kcal"] = value
    if value is True or value == 25.0:
        record["ref"]["content_digest"] = digest(record["record"])
    with pytest.raises(ValidationError):
        AnalysisHandoff.model_validate(raw)


@pytest.mark.parametrize("group", ["nutrition_records", "storage_rules", "source_versions"])
def test_every_record_payload_is_bound_to_its_digest(group):
    raw = deepcopy(FIXTURE["handoff"])
    raw["data_view"]["manifest"][group][0]["record"]["changed"] = True
    with pytest.raises(ValidationError, match="RECORD_DIGEST_MISMATCH"):
        AnalysisHandoff.model_validate(raw)


def test_aggregate_digest_is_checked_after_per_record_hashes():
    raw = deepcopy(FIXTURE["handoff"])
    raw["data_view"]["manifest"]["binding"]["input_version"] += 1
    with pytest.raises(ValidationError, match="MANIFEST_DIGEST_MISMATCH"):
        AnalysisHandoff.model_validate(raw)


def test_references_are_an_exact_ordered_projection():
    raw = deepcopy(FIXTURE["handoff"])
    raw["data_view"]["manifest"]["references"].reverse()
    with pytest.raises(ValidationError, match="MANIFEST_REFERENCE_PROJECTION_MISMATCH"):
        AnalysisHandoff.model_validate(raw)


def test_duplicate_identity_is_rejected_even_with_different_valid_payload_digest():
    raw = deepcopy(FIXTURE["handoff"])
    manifest = raw["data_view"]["manifest"]
    extra = deepcopy(manifest["nutrition_records"][0])
    extra["record"]["nutrients"]["energy_kcal"] = "99.0000"
    extra["ref"]["content_digest"] = digest(extra["record"])
    manifest["nutrition_records"].append(extra)
    with pytest.raises(ValidationError, match="DUPLICATE_MANIFEST_REFERENCE"):
        AnalysisHandoff.model_validate(raw)


def test_source_reference_requires_matching_full_identity_and_digest():
    raw = deepcopy(FIXTURE["handoff"])
    manifest = raw["data_view"]["manifest"]
    entry = manifest["nutrition_records"][0]
    entry["record"]["source_refs"][0]["content_digest"] = "0" * 64
    entry["ref"]["content_digest"] = digest(entry["record"])
    manifest["references"][0] = deepcopy(entry["ref"])
    with pytest.raises(ValidationError, match="MANIFEST_SOURCE_REFERENCE_MISMATCH"):
        AnalysisHandoff.model_validate(raw)


def test_record_version_type_cannot_differ_from_reference_version():
    raw = deepcopy(FIXTURE["handoff"])
    entry = raw["data_view"]["manifest"]["nutrition_records"][0]
    entry["record"]["record_version"] = "1"
    entry["ref"]["content_digest"] = digest(entry["record"])
    with pytest.raises(ValidationError, match="RECORD_REFERENCE_MISMATCH"):
        AnalysisHandoff.model_validate(raw)


def test_version_keys_preserve_string_and_integer_identity():
    raw = FIXTURE["handoff"]["data_view"]["manifest"]["references"][0]
    numeric = RecordReference.model_validate(raw)
    textual = RecordReference.model_validate({**raw, "version": "1"})
    assert reference_key(numeric) != reference_key(textual)


@pytest.mark.parametrize("version", [True, False, 1.0, -1, "", "   "])
def test_unsafe_reference_versions_are_rejected(version):
    raw = FIXTURE["handoff"]["data_view"]["manifest"]["references"][0]
    with pytest.raises(ValidationError):
        RecordReference.model_validate({**raw, "version": version})


def test_unknown_manifest_version_is_not_parsed_as_legacy():
    raw = deepcopy(FIXTURE["legacy_view"])
    raw["manifest"]["schema_version"] = "analysis-data-view-v99"
    with pytest.raises(ValidationError, match="UNSUPPORTED_MANIFEST_VERSION"):
        AnalysisDataView.model_validate(raw)


def test_cross_household_candidate_binding_is_rejected():
    raw = deepcopy(FIXTURE["handoff"])
    raw["candidate"]["binding"]["household_id"] = "another_household"
    with pytest.raises(ValidationError, match="SCOPE_MISMATCH"):
        AnalysisHandoff.model_validate(raw)


def test_capture_preserves_explicit_false_and_null_before_defaults():
    raw = {"opened": False, "history": {"complete": None}, "labels": [], "empty": {}}
    assert capture_provided_fields(raw) == ["opened", "history.complete", "labels", "empty"]


@pytest.mark.parametrize(
    "before,after,fields,expected",
    [
        (True, False, ["opened"], ["opened"]),
        (True, False, [], []),
        (None, False, ["opened"], []),
        (False, False, ["opened"], []),
    ],
)
def test_explicit_conflicts_ignore_defaults_and_unknowns(before, after, fields, expected):
    previous, current = deepcopy(FIXTURE["authority"]), deepcopy(FIXTURE["authority"])
    previous.update(raw_request={"opened": before}, provided_fields=["opened"], field_evidence=[])
    current.update(raw_request={"opened": after}, provided_fields=fields, field_evidence=[])
    assert (
        explicit_field_conflicts(
            AnalysisAuthorityContext.model_validate(previous),
            AnalysisAuthorityContext.model_validate(current),
        )
        == expected
    )


def test_conflict_comparison_checks_scope_first():
    previous = AnalysisAuthorityContext.model_validate(FIXTURE["authority"])
    current = deepcopy(FIXTURE["authority"])
    current["binding"]["food_index"] = 1
    with pytest.raises(ValueError, match="SCOPE_MISMATCH"):
        explicit_field_conflicts(previous, AnalysisAuthorityContext.model_validate(current))


def test_provided_fields_must_exist_in_original_payload():
    raw = deepcopy(FIXTURE["authority"])
    raw["provided_fields"].append("missing.path")
    with pytest.raises(ValidationError, match="PROVIDED_FIELD_NOT_IN_PAYLOAD"):
        AnalysisAuthorityContext.model_validate(raw)


def test_explicit_evidence_cannot_change_actor_or_value():
    raw = deepcopy(FIXTURE["authority"])
    raw["field_evidence"][0]["confirmed_by"] = "another_user"
    with pytest.raises(ValidationError, match="CONFIRMATION_SCOPE_MISMATCH"):
        AnalysisAuthorityContext.model_validate(raw)
    raw = deepcopy(FIXTURE["authority"])
    raw["field_evidence"][0]["value"] = True
    with pytest.raises(ValidationError, match="EXPLICIT_EVIDENCE_MISMATCH"):
        AnalysisAuthorityContext.model_validate(raw)


def test_valid_offline_publication_bindings_pass(publication):
    result = validate_analysis_publication(**publication)
    assert result.operation_id == publication["request"].operation_id


@pytest.mark.parametrize(
    "field",
    [
        "expected_execution_generation",
        "expected_lease_generation",
        "expected_authority_revision",
        "expected_current_pointer_version",
    ],
)
def test_stale_generation_and_pointer_are_blocked(publication, field):
    setattr(publication["request"], field, 0)
    with pytest.raises(ValueError):
        validate_analysis_publication(**publication)


@pytest.mark.parametrize(
    "version_field", ["calculation_version", "rounding_version", "display_version"]
)
def test_unknown_policies_are_rejected(publication, version_field):
    raw = publication["request"].model_dump(mode="json")
    raw["policies"][version_field] = "unknown"
    with pytest.raises(ValidationError):
        AnalysisPublicationRequest.model_validate(raw)


def test_mixed_registered_policy_combinations_are_rejected(publication):
    raw = publication["request"].model_dump(mode="json")
    raw["policies"]["rounding_version"] = "t06-4dp-half-even-v1"
    with pytest.raises(ValidationError, match="POLICY_VERSION_MISMATCH"):
        AnalysisPublicationRequest.model_validate(raw)


@pytest.mark.parametrize("field", ["authority", "handoff"])
def test_fixture_authority_never_becomes_publish_authority(publication, field):
    publication[field].example_only = True
    with pytest.raises(ValueError, match="EXAMPLE_CANNOT_PUBLISH"):
        validate_analysis_publication(**publication)


def test_revoked_authority_is_blocked(publication):
    checks = publication["authority"].verification
    checks.grant = "revoked"
    checks.revoked_at = "2026-11-09T08:01:00Z"
    with pytest.raises(ValueError, match="AUTH_REVOKED"):
        validate_analysis_publication(**publication)


def test_elapsed_deadline_is_rechecked_at_publication(publication):
    publication["now"] = datetime(2026, 11, 9, 8, 2, tzinfo=UTC)
    with pytest.raises(ValueError, match="VIEW_EXPIRED"):
        validate_analysis_publication(**publication)


def test_publication_revalidates_nested_models_after_mutation(publication):
    publication["handoff"].data_view.manifest.nutrition_records[0].record["changed"] = True
    with pytest.raises(ValidationError, match="RECORD_DIGEST_MISMATCH"):
        validate_analysis_publication(**publication)


def test_result_digest_is_rechecked_after_mutation(publication):
    publication["request"].result["changed"] = True
    with pytest.raises(ValidationError, match="RESULT_DIGEST_MISMATCH"):
        validate_analysis_publication(**publication)


def test_archival_receipt_does_not_require_a_current_pointer():
    raw = deepcopy(FIXTURE["publication_receipt"])
    raw.update(outcome="archived", current_pointer_version=None)
    assert AnalysisPublicationReceipt.model_validate(raw).current_pointer_version is None


def test_published_receipt_requires_committed_pointer():
    raw = deepcopy(FIXTURE["publication_receipt"])
    raw["current_pointer_version"] = None
    with pytest.raises(ValidationError):
        AnalysisPublicationReceipt.model_validate(raw)


def test_legacy_views_are_readable_but_new_publication_requires_v2(publication):
    legacy = AnalysisDataView.model_validate(FIXTURE["legacy_view"])
    publication["handoff"].data_view = legacy
    with pytest.raises(ValueError, match="EXAMPLE_CANNOT_PUBLISH|UNSUPPORTED_MANIFEST_VERSION"):
        validate_analysis_publication(**publication)
