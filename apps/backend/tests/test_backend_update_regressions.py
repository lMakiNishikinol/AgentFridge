"""Regression checks for the reviewed feature/backend update."""

from decimal import Decimal

import pytest
from pydantic import ValidationError
from sqlalchemy import inspect

from app.db.models import migration_metadata
from app.inventory.models import FoodLot
from app.inventory.schemas import LotCorrection
from app.vision.contracts import RecognizedFood
from tests.conftest import ORIGIN


@pytest.mark.postgres
def test_business_metadata_matches_the_migrated_schema(database):
    from app.catalog.models import CatalogFood

    registered = set(migration_metadata().tables)
    with database() as db:
        migrated = set(inspect(db.bind).get_table_names()) - {"alembic_version"}
    assert registered == migrated
    assert CatalogFood.__tablename__ not in registered


@pytest.mark.postgres
def test_blank_unit_cannot_replace_a_known_quantity(logged_in, database, identities):
    client, session = logged_in
    with database.begin() as db:
        db.add(
            FoodLot(
                id="lot_unit_review",
                household_id=identities["first"],
                name="单位回归样本",
                category="fresh",
                quantity=Decimal("1"),
                unit="g",
            )
        )
    response = client.post(
        "/api/v1/inventory/lot_unit_review/corrections",
        headers={
            "Origin": ORIGIN,
            "X-CSRF-Token": session["csrf_token"],
            "Idempotency-Key": "unit-review",
        },
        json={"expected_version": 0, "reason": "修正单位", "quantity": "2", "unit": " \t "},
    )
    assert response.status_code == 422
    with database() as db:
        row = db.get(FoodLot, "lot_unit_review")
        assert row.quantity == Decimal("1") and row.unit == "g" and row.version == 0


@pytest.mark.parametrize("unit", [" ", "\t", "\n"])
def test_recognition_requires_a_nonblank_unit(unit):
    with pytest.raises(ValidationError):
        RecognizedFood(
            name="开放名称",
            category="snack",
            quantity="1",
            unit=unit,
            evidence_frame_ids=["frame_1"],
        )


def test_explicit_units_are_trimmed_before_storage_or_recognition():
    correction = LotCorrection(expected_version=0, reason="核对单位", unit=" g ")
    food = RecognizedFood(
        name="开放名称", category="snack", quantity="1", unit=" 袋 ", evidence_frame_ids=["frame_1"]
    )
    assert correction.unit == "g" and food.unit == "袋"
