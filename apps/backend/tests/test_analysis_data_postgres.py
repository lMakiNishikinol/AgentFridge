"""Opt-in disposable PostgreSQL tests. Source delivered; NOT run in this batch.

Uses the existing _test database guard/fixture. Running these fixtures migrates and
cleans that database: requires separate explicit authorization. No authority mocks
or assertions that database constraints prove runtime publication authorization.
"""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.analysis_data.models import (
    AnalysisItemConfirmation,
    AnalysisObservation,
    AnalysisOperationReceipt,
    AnalysisSourceVersion,
)
from app.analysis_data.schemas import canonical_digest, version_key

pytestmark = pytest.mark.postgres


def receipt(home, identifier):
    return AnalysisOperationReceipt(
        household_id=home,
        id=identifier,
        service_identity="isolated-worker",
        operation_id="same-operation",
        action="archive",
        request_digest="0" * 64,
        original_receipt={"published_current": False},
    )


def test_analysis_transaction_rollback_removes_receipt(database, identities):
    with pytest.raises(RuntimeError, match="intentional rollback"), database.begin() as db:
        db.add(receipt(identities["first"], "rolled-back"))
        db.flush()
        raise RuntimeError("intentional rollback")
    with database() as db:
        assert db.scalar(select(func.count()).select_from(AnalysisOperationReceipt)) == 0


def test_concurrent_duplicate_receipts_have_one_winner(database, identities):
    barrier = Barrier(2)

    def submit(identifier):
        try:
            with database.begin() as db:
                barrier.wait(timeout=10)
                db.add(receipt(identities["first"], identifier))
                db.flush()
            return "committed"
        except IntegrityError as exc:
            return exc.orig.sqlstate

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(submit, ["receipt-a", "receipt-b"]))
    assert sorted(results) == ["23505", "committed"]
    with database() as db:
        assert db.scalar(select(func.count()).select_from(AnalysisOperationReceipt)) == 1


def test_confirmation_cannot_reference_another_households_observation(database, identities):
    with database.begin() as db:
        db.add(
            AnalysisObservation(
                household_id=identities["first"],
                id="observation",
                version=1,
                event_id="event",
                event_version=1,
                inference_run_id="run",
                content_digest="0" * 64,
                item_count=1,
                payload={"items": [{}]},
            )
        )
    with pytest.raises(IntegrityError) as error, database.begin() as db:
        db.add(
            AnalysisItemConfirmation(
                household_id=identities["second"],
                id="confirmation",
                version=1,
                observation_ref="observation",
                observation_version=1,
                food_index=0,
                raw_request={},
                provided_fields=[],
                evidence_refs=[],
                actor_ref="user",
            )
        )
    assert error.value.orig.sqlstate == "23503"


def test_jsonb_roundtrip_preserves_version_types_null_zero_and_decimal(database, identities):
    payload = {"fiber_g": None, "fat_g": "0.00", "weight_g": "250.00000000"}
    with database.begin() as db:
        for version in (1, "1"):
            db.add(
                AnalysisSourceVersion(
                    household_id=identities["first"],
                    id="reference",
                    kind="nutrition_record",
                    version_key=version_key(version),
                    version=version,
                    payload=payload,
                    content_digest=canonical_digest(payload),
                    source_refs=[],
                )
            )
    with database() as db:
        rows = db.scalars(select(AnalysisSourceVersion)).all()
        assert {version_key(r.version) for r in rows} == {"1", '"1"'}
        assert len(rows) == 2 and all(r.payload == payload for r in rows)
