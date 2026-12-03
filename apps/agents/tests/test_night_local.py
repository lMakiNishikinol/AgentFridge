import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

TERMUX_ROOT = Path(__file__).resolve().parents[1] / "deploy" / "termux"
sys.path.insert(0, str(TERMUX_ROOT))

from fridge_agents.orchestration.preferences import (
    NightEvidence,
    NightEvidenceBatch,
    PreferenceSignal,
    aggregate_preferences,
)
from night_local import cli as local_cli
from night_local.core import (
    NightEvidenceBatch as LocalNightEvidenceBatch,
)
from night_local.core import (
    aggregate_preferences as aggregate_local_preferences,
)


def _batch():
    start = datetime.fromisoformat("2026-11-01T20:00:00+08:00")
    evidence = []
    for index in range(7):
        evidence.append(
            NightEvidence(
                evidence_id=f"support-{index}",
                kind="recipe_prepared",
                occurred_at=start + timedelta(days=index),
                version=1,
                structured_preferences=[
                    PreferenceSignal(key="cooking_preference", value="清淡")
                ],
            )
        )
    evidence.append(
        NightEvidence(
            evidence_id="oppose-1",
            kind="recipe_accepted",
            occurred_at=start + timedelta(days=6, hours=1),
            version=1,
            structured_preferences=[
                PreferenceSignal(
                    key="cooking_preference",
                    value="清淡",
                    stance="oppose",
                )
            ],
        )
    )
    return NightEvidenceBatch(
        batch_id="night-batch",
        context_id="household-context",
        expected_profile_version=5,
        window_start=start,
        window_end=start + timedelta(days=7),
        evidence=evidence,
    )


def _candidate_tuple(candidate):
    return (
        candidate.key,
        candidate.value,
        candidate.score,
        candidate.support_count,
        candidate.oppose_count,
    )


def test_night_local_aggregation_matches_cloud_implementation_exactly():
    source_batch = _batch()
    local_batch = LocalNightEvidenceBatch.model_validate_json(
        source_batch.model_dump_json()
    )

    cloud = aggregate_preferences(source_batch)
    local = aggregate_local_preferences(local_batch)

    assert local.effective_days == cloud.effective_days
    assert local.maturity_factor == cloud.maturity_factor
    assert [_candidate_tuple(item) for item in local.candidates] == [
        _candidate_tuple(item) for item in cloud.candidates
    ]


def test_weak_only_volume_is_rejected_by_local_and_cloud():
    batch = _batch()
    first = batch.evidence[0]
    batch.evidence = [
        first.model_copy(update={"evidence_id": f"weak-{n}", "kind": "recipe_accepted"})
        for n in range(100)
    ]
    local = LocalNightEvidenceBatch.model_validate_json(batch.model_dump_json())
    assert aggregate_preferences(batch).candidates == []
    assert aggregate_local_preferences(local).candidates == []


def test_night_local_cli_writes_expected_json(tmp_path):
    batch_path = tmp_path / "batch.json"
    output_path = tmp_path / "result.json"
    batch_path.write_text(_batch().model_dump_json(indent=2), encoding="utf-8")

    status = local_cli.main(["--batch", str(batch_path), "--out", str(output_path)])

    result = json.loads(output_path.read_text(encoding="utf-8"))
    assert status == 0
    assert set(result) == {"effective_days", "maturity_factor", "candidates"}
    assert result["effective_days"] == 7
    assert result["maturity_factor"] == "1"
    assert result["candidates"][0]["score"] == "6.758620689655172413793103448"
