"""Query completeness checks over correctly rehashed synthetic snapshots; no SQL."""

from copy import deepcopy

import pytest
from pydantic import ValidationError

from app.analysis_data.schemas import ResultSubmission, canonical_digest
from tests.analysis_data.test_analysis_output import captured_case, receive


def submission():
    return receive(captured_case()).snapshot_payload()


def rehash(raw):
    raw["payload_digest"] = canonical_digest(raw["payload"])
    return raw


def competitor(raw, eligibility="eligible", *, same_id=False):
    snapshot = raw["payload"]["input_snapshot"]
    manifest = deepcopy(snapshot["manifest"])
    entry = deepcopy(manifest["nutrition_records"][0])
    if same_id:
        entry["record"]["record_version"] = 2
        entry["ref"]["version"] = 2
    else:
        entry["record"]["record_ref"] = entry["ref"]["id"] = "second-reference"
    entry["ref"]["content_digest"] = canonical_digest(entry["record"])
    manifest["nutrition_records"].append(entry)
    manifest["references"] = [
        row["ref"]
        for group in ("nutrition_records", "storage_rules", "source_versions")
        for row in manifest[group]
    ]
    digest = canonical_digest(manifest)
    snapshot["manifest"] = deepcopy(manifest)
    snapshot["data_view"]["manifest"] = deepcopy(manifest)
    snapshot["data_view"]["manifest_digest"] = digest
    raw["manifest_digest"] = digest
    candidate = deepcopy(raw["payload"]["reference_queries"]["nutrition"]["candidates"][0])
    candidate.update(
        ref=entry["ref"],
        eligibility=eligibility,
        missing_fields=["weight_g"] if eligibility == "needs_input" else [],
    )
    raw["payload"]["reference_queries"]["nutrition"]["candidates"].append(candidate)
    return rehash(raw)


def explicit(raw):
    identifier = raw["payload"]["nutrition_record_id"]
    for frozen in (raw["frozen_input"], raw["payload"]["input_snapshot"]):
        frozen["raw_input"]["nutrition_record_id"] = identifier
        frozen["effective_input"]["nutrition_record_id"] = identifier
        if "nutrition_record_id" not in frozen["provided_fields"]:
            frozen["provided_fields"].append("nutrition_record_id")
    return rehash(raw)


@pytest.mark.parametrize("status", ["eligible", "needs_input"])
def test_matched_cannot_hide_unresolved_competitors(status):
    raw = competitor(submission(), status)
    with pytest.raises(ValidationError, match="ANALYSIS_SELECTION_AMBIGUOUS"):
        ResultSubmission.model_validate(raw)


def test_known_ineligible_competitor_does_not_break_unique_match():
    raw = competitor(submission(), "ineligible")
    assert ResultSubmission.model_validate(raw).payload == raw["payload"]


@pytest.mark.parametrize("status", ["eligible", "needs_input"])
def test_explicit_id_resolves_other_ids_but_not_same_id_versions(status):
    raw = explicit(competitor(submission(), status))
    assert ResultSubmission.model_validate(raw).payload == raw["payload"]
    raw = explicit(competitor(submission(), status, same_id=True))
    with pytest.raises(ValidationError, match="ANALYSIS_SELECTION_AMBIGUOUS"):
        ResultSubmission.model_validate(raw)


@pytest.mark.parametrize(
    "change", ["wrong_kind", "duplicate", "unknown_eligibility", "bad_pending"]
)
def test_query_candidates_require_matching_kind_unique_refs_and_valid_eligibility(change):
    raw = submission()
    candidates = raw["payload"]["reference_queries"]["nutrition"]["candidates"]
    if change == "wrong_kind":
        candidates[0]["ref"] = raw["payload"]["input_snapshot"]["manifest"]["storage_rules"][0][
            "ref"
        ]
    elif change == "duplicate":
        candidates.append(deepcopy(candidates[0]))
    else:
        candidates[0].update(
            eligibility="unknown" if change == "unknown_eligibility" else "needs_input",
            missing_fields=[],
        )
    with pytest.raises(ValidationError):
        ResultSubmission.model_validate(rehash(raw))


@pytest.mark.parametrize("status", ["ambiguous", "missing"])
def test_unselected_history_retains_competitor_evidence(status):
    raw = competitor(submission())
    output = raw["payload"]
    output.update(
        nutrition_record_id=None,
        nutrition_for_weight=None,
        nutrition_per_100g=None,
        nutrition_sources=[],
        calculation_versions=None,
    )
    output["reference_queries"]["nutrition"]["status"] = status
    raw["selected_refs"] = []
    assert ResultSubmission.model_validate(rehash(raw)).payload == output


def test_legacy_without_consumer_snapshot_preserves_original_request():
    raw = submission()
    raw["payload"].pop("input_snapshot")
    raw["payload"].pop("reference_queries")
    assert ResultSubmission.model_validate(rehash(raw)).payload == raw["payload"]
