"""Pure unit integrity/compatibility tests, not SQL execution or concurrency evidence."""

import json
from copy import deepcopy
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.analysis_data.schemas import (
    CandidateEligibility,
    InternalManifest,
    ManifestRef,
    PublicationState,
    UnsupportedManifestVersion,
    canonical_digest,
    read_manifest,
    version_key,
)


def check(raw):
    return read_manifest(raw, canonical_digest(raw))


def projection(raw):
    return [
        deepcopy(item["ref"])
        for group in ("nutrition_records", "storage_rules", "source_versions")
        for item in raw[group]
    ]


def test_a_v2_exact_published_hash_and_partial_nutrients(view_v2):
    parsed = read_manifest(view_v2["manifest"], view_v2["manifest_digest"])
    assert parsed.original() == view_v2["manifest"]
    assert parsed.records[0].record["nutrients"]["protein_g"] is None
    assert parsed.digest() == "d0b5ad05269588ad5752179394491bd8220a8e22d85ea6c59a991259cc8ae583"


def test_candidate_and_view_eligibility_are_independent(view_v2):
    candidate = CandidateEligibility(
        eligibility="needs_input", missing_fields=["weight_g"], assessment_version="offline-test"
    )
    live = PublicationState(
        status="eligible",
        can_publish=True,
        checked_at="2026-11-09T08:01:00Z",
        valid_until="2026-11-09T08:02:00Z",
    )
    digest = canonical_digest(view_v2["manifest"])
    view_v2["eligibility"] = live.model_dump(mode="json")
    assert candidate.eligibility == "needs_input"
    assert view_v2["eligibility"]["can_publish"] is True
    assert canonical_digest(view_v2["manifest"]) == digest
    candidate = CandidateEligibility(eligibility="eligible", assessment_version="offline-test")
    view_v2["eligibility"]["status"] = "withdrawn"
    view_v2["eligibility"]["can_publish"] = False
    assert candidate.eligibility == "eligible"
    assert canonical_digest(view_v2["manifest"]) == digest


@pytest.mark.parametrize(
    "group,kind",
    [
        ("nutrition_records", "source_version"),
        ("storage_rules", "nutrition_record"),
        ("source_versions", "storage_rule"),
        ("nutrition_records", "nutrition_reference"),
    ],
)
def test_cross_group_and_old_kind_rejected(view_v2, group, kind):
    raw = view_v2["manifest"]
    raw[group][0]["ref"]["kind"] = kind
    raw["references"] = projection(raw)
    with pytest.raises(ValueError):
        check(raw)


@pytest.mark.parametrize("mutation", ["omit", "extra", "reorder", "digest", "version_type"])
def test_reference_projection_must_match_exactly(view_v2, mutation):
    raw = view_v2["manifest"]
    if mutation == "omit":
        raw["references"].pop()
    elif mutation == "extra":
        raw["references"].append(deepcopy(raw["references"][0]))
    elif mutation == "reorder":
        raw["references"].reverse()
    elif mutation == "digest":
        raw["references"][0]["content_digest"] = "0" * 64
    else:
        raw["references"][0]["version"] = "1"
    with pytest.raises(ValueError):
        check(raw)


@pytest.mark.parametrize("mutation", ["duplicate", "same_version_other_digest", "other_content"])
def test_duplicate_identity_or_changed_content_rejected(view_v2, mutation):
    raw = view_v2["manifest"]
    item = deepcopy(raw["nutrition_records"][0])
    if mutation == "same_version_other_digest":
        item["record"]["food_name"] = "另一记录"
        item["ref"]["content_digest"] = canonical_digest(item["record"])
    elif mutation == "other_content":
        item["record"]["nutrients"]["energy_kcal"] = "999"
    raw["nutrition_records"].append(item)
    raw["references"] = projection(raw)
    with pytest.raises(ValueError):
        check(raw)


@pytest.mark.parametrize(
    "mutation", ["missing", "changed_source", "wrong_source_version", "wrong_source_kind"]
)
def test_source_dependency_closure_rejected(view_v2, mutation):
    raw = view_v2["manifest"]
    if mutation == "missing":
        raw["source_versions"].pop(0)
    elif mutation == "changed_source":
        raw["source_versions"][0]["record"]["text"] = "未经版本升级的改动"
    else:
        record = raw["nutrition_records"][0]
        if mutation == "wrong_source_version":
            record["record"]["source_refs"][0]["version"] = "1"
        else:
            record["record"]["source_refs"][0]["kind"] = "nutrition_record"
        record["ref"]["content_digest"] = canonical_digest(record["record"])
    raw["references"] = projection(raw)
    with pytest.raises(ValueError):
        check(raw)


@pytest.mark.parametrize(
    "field,value", [("record_ref", "other"), ("record_version", "1"), ("record_version", True)]
)
def test_ref_record_identity_and_version_must_agree(view_v2, field, value):
    raw = view_v2["manifest"]
    item = raw["nutrition_records"][0]
    item["record"][field] = value
    item["ref"]["content_digest"] = canonical_digest(item["record"])
    raw["references"] = projection(raw)
    with pytest.raises(ValueError):
        check(raw)


@pytest.mark.parametrize("version", [True, False, -1, 1.0, None, ""])
def test_invalid_version_types_rejected(version):
    with pytest.raises(ValueError):
        ManifestRef(kind="nutrition_record", id="demo", version=version, content_digest="0" * 64)


def test_numeric_and_string_versions_are_distinct_without_conversion(view_v2):
    assert version_key(1) != version_key("1")
    raw = view_v2["manifest"]
    second = deepcopy(raw["nutrition_records"][0])
    second["record"]["record_version"] = "1"
    second["ref"]["version"] = "1"
    second["ref"]["content_digest"] = canonical_digest(second["record"])
    raw["nutrition_records"].append(second)
    raw["references"] = projection(raw)
    parsed = check(raw)
    assert type(parsed.records[0].ref.version) is int
    assert type(parsed.records[1].ref.version) is str


def test_outer_hash_covers_binding_policies_order_and_times(view_v2):
    for path in ("binding", "policies", "created_at"):
        raw = deepcopy(view_v2["manifest"])
        if path == "binding":
            raw[path]["input_version"] += 1
        elif path == "policies":
            raw[path]["display_version"] = "other"
        else:
            raw[path] = "2026-11-09T07:59:00Z"
        with pytest.raises(ValueError, match="digest"):
            read_manifest(raw, view_v2["manifest_digest"])


def test_v1_original_structure_and_digest_preserved():
    path = Path(__file__).parent / "fixtures/a_legacy_v1.json"
    view = json.loads(path.read_text(encoding="utf-8"))
    parsed = read_manifest(view["manifest"], view["manifest_digest"])
    assert parsed.original() == view["manifest"]
    assert parsed.original()["created_at"].endswith("Z")
    assert parsed.digest() == view["manifest_digest"]
    with pytest.raises(UnsupportedManifestVersion, match="EXPLICIT_ADAPTER"):
        _ = parsed.records
    copied = parsed.original()
    copied["nutrition_records"].clear()
    assert parsed.original()["nutrition_records"]


@pytest.mark.parametrize(
    "version", ["analysis-data-view-v3", "analysis-data-internal-draft-1", None]
)
def test_unknown_schema_version_rejected_without_guessing(view_v2, version):
    raw = view_v2["manifest"]
    raw["schema_version"] = version
    with pytest.raises(UnsupportedManifestVersion, match="UNSUPPORTED_MANIFEST_VERSION"):
        check(raw)


def test_realtime_eligibility_cannot_be_inserted_into_manifest(view_v2):
    raw = view_v2["manifest"]
    raw["eligibility"] = view_v2["eligibility"]
    with pytest.raises(ValidationError):
        check(raw)


def test_simulated_hash_collision_still_rejects_distinct_record_bodies(view_v2, monkeypatch):
    # Artificial digest stub tests the explicit collision guard, not cryptographic strength.
    raw = view_v2["manifest"]
    for group in ("nutrition_records", "storage_rules", "source_versions"):
        for item in raw[group]:
            item["ref"]["content_digest"] = "a" * 64
            for ref in item["record"].get("source_refs", []):
                ref["content_digest"] = "a" * 64
    raw["references"] = projection(raw)
    monkeypatch.setattr("app.analysis_data.schemas.canonical_digest", lambda value: "a" * 64)
    monkeypatch.setattr("fridge_bridge.analysis.digest", lambda value: "a" * 64)
    with pytest.raises(ValidationError, match="different complete records"):
        InternalManifest.model_validate(raw)
