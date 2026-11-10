"""Pure compatibility guards against A-delivered DTOs, not trusted runtime verification."""

import json
from copy import deepcopy
from pathlib import Path

import pytest
from fridge_bridge.analysis import (
    AnalysisManifestV1,
    AnalysisManifestV2,
    FrozenRecord,
    RecordReference,
    reference_key,
)
from pydantic import ValidationError

from app.analysis_data.schemas import (
    Binding,
    CandidateEligibility,
    FrozenInput,
    InternalRecord,
    ManifestRef,
    Policies,
    adapt_publication_request,
    canonical_digest,
    read_manifest,
)


@pytest.fixture
def public_packet():
    path = (
        Path(__file__).resolve().parents[4] / "packages/bridge-contracts/fixtures/analysis_v1.json"
    )
    return json.loads(path.read_text(encoding="utf-8"))


def adapt(packet):
    context = packet["authority"]
    frozen = FrozenInput(
        raw_input=context["raw_request"],
        provided_fields=context["provided_fields"],
        effective_input=context["raw_request"],
        as_of="2026-11-09T08:00:00Z",
        raw_provenance="ingress_capture",
    )
    refs = packet["handoff"]["data_view"]["manifest"]["references"][:1]
    return adapt_publication_request(
        packet["publication_request"],
        handoff=packet["handoff"],
        context_snapshot=context,
        frozen_input=frozen,
        selected_refs=refs,
    )


def test_public_request_adapter_preserves_result_evidence_and_example_marker(public_packet):
    request = adapt(public_packet)
    assert request.payload == public_packet["publication_request"]["result"]
    assert request.payload_digest == public_packet["publication_request"]["result_digest"]
    assert (
        request.field_evidence[0].model_dump(mode="json")
        == public_packet["authority"]["field_evidence"][0]
    )
    assert request.example_only is True
    assert request.expected.authority_ref == public_packet["authority"]["verification"]["grant_ref"]
    assert request.candidate.binding == request.binding


@pytest.mark.parametrize("change", ["scope", "view", "policy", "grant"])
def test_public_adapter_rejects_inconsistent_envelopes(public_packet, change):
    if change == "scope":
        public_packet["publication_request"]["binding"]["input_version"] += 1
    elif change == "view":
        public_packet["publication_request"]["data_view_ref"] = "another_view"
    elif change == "policy":
        public_packet["publication_request"]["policies"] = {
            "calculation_version": "t06-decimal28-v1",
            "rounding_version": "t06-4dp-half-even-v1",
            "display_version": "t06-display-4dp-v1",
        }
    else:
        checks = public_packet["authority"]["verification"]
        checks["grant"], checks["grant_ref"] = "unverifiable", None
    with pytest.raises(ValueError):
        adapt(public_packet)


@pytest.mark.parametrize("version", [0, 1, "1", "release-1"])
def test_reference_identity_agrees_with_public_dto_for_json_version_types(version):
    raw = dict(kind="source_version", id="source", version=version, content_digest="0" * 64)
    local = ManifestRef.model_validate(raw)
    public = RecordReference.model_validate(raw)
    assert local.key() == reference_key(public)
    assert type(local.version) is type(public.version)


@pytest.mark.parametrize("version", [" ", "x" * 129, True, -1, 1.5])
def test_public_and_local_reference_reject_same_invalid_versions(version):
    raw = dict(kind="source_version", id="source", version=version, content_digest="0" * 64)
    for cls in (ManifestRef, RecordReference):
        with pytest.raises(ValidationError):
            cls.model_validate(raw)


@pytest.mark.parametrize(
    "change", ["sources_missing", "sources_empty", "invalid_basis", "nutrients_empty"]
)
def test_record_validation_matches_public_constraints(view_v2, change):
    item = deepcopy(view_v2["manifest"]["nutrition_records"][0])
    if change == "sources_missing":
        item["record"].pop("source_refs")
    elif change == "sources_empty":
        item["record"]["source_refs"] = []
    elif change == "invalid_basis":
        item["record"]["basis"]["quantity"] = "0"
    else:
        item["record"]["nutrients"] = {}
    item["ref"]["content_digest"] = canonical_digest(item["record"])
    for cls in (InternalRecord, FrozenRecord):
        with pytest.raises(ValueError):
            cls.model_validate(item)


def test_registered_policy_combinations_and_food_index_bound(view_v2):
    with pytest.raises(ValidationError):
        Policies(
            calculation_version="nutrition-decimal50-v1",
            rounding_version="t06-4dp-half-even-v1",
            display_version="nutrition-display-2dp-v1",
        )
    raw = deepcopy(view_v2["manifest"]["binding"])
    raw["food_index"] = 100
    with pytest.raises(ValidationError):
        Binding.model_validate(raw)


@pytest.mark.parametrize(
    "eligibility,fields",
    [("eligible", ["weight_g"]), ("needs_input", []), ("needs_input", ["weight_g", "weight_g"])],
)
def test_candidate_missing_fields_are_consistent(eligibility, fields):
    with pytest.raises(ValidationError):
        CandidateEligibility(
            eligibility=eligibility, missing_fields=fields, assessment_version="test"
        )


@pytest.mark.parametrize("fields", [["/weight_g"], ["missing"], ["weight_g..bad"]])
def test_provided_paths_must_be_public_dot_paths_present_in_original(fields):
    with pytest.raises(ValidationError):
        FrozenInput(
            raw_input={"weight_g": "1"},
            provided_fields=fields,
            effective_input={},
            as_of="2026-11-09T08:00:00Z",
            raw_provenance="ingress_capture",
        )


def test_actual_public_fixture_v2_is_consumed_without_digest_rewrite():
    path = (
        Path(__file__).resolve().parents[4] / "packages/bridge-contracts/fixtures/analysis_v1.json"
    )
    fixture = json.loads(path.read_text(encoding="utf-8"))

    # Find the A-owned v2 data_view directly; do not copy/rewrite the shared fixture.
    def find(value):
        if isinstance(value, dict):
            if value.get("manifest", {}).get("schema_version") == "analysis-data-view-v2":
                return value
            for child in value.values():
                found = find(child)
                if found:
                    return found
        elif isinstance(value, list):
            for child in value:
                found = find(child)
                if found:
                    return found
        return None

    view = find(fixture)
    assert view is not None
    public = AnalysisManifestV2.model_validate(view["manifest"])
    local = read_manifest(view["manifest"], view["manifest_digest"])
    assert local.original() == view["manifest"]
    assert canonical_digest(public.model_dump(mode="json")) == local.digest()


def test_public_legacy_extension_is_preserved_without_assuming_v2(view_v2):
    path = Path(__file__).parent / "fixtures/a_legacy_v1.json"
    raw = json.loads(path.read_text(encoding="utf-8"))["manifest"]
    raw["original_import_note"] = "legacy metadata retained unchanged"
    AnalysisManifestV1.model_validate(raw)
    parsed = read_manifest(raw, canonical_digest(raw))
    assert parsed.original() == raw
    assert "references" not in parsed.original()
