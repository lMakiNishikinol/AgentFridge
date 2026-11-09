"""Real PostgreSQL import fencing, atomic rollback and lossless typed values."""

from copy import deepcopy
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import null, select
from sqlalchemy.exc import IntegrityError

from app.inventory.models import FoodLot
from app.sessions.models import Household
from scripts.database_snapshot import apply_snapshot, capture, decode_value, digest, validate

pytestmark = pytest.mark.postgres


def test_snapshot_round_trip_preserves_sql_json_null_decimal_and_microseconds(database, identities):
    with database.begin() as db:
        for identity, nutrition in [("sql_null", null()), ("json_null", None)]:
            db.execute(
                FoodLot.__table__.insert().values(
                    id=identity,
                    household_id=identities["first"],
                    name="苹果🍎",
                    category="unknown",
                    quantity=Decimal("12.5000"),
                    unit="g",
                    nutrition=nutrition,
                    stored_at=datetime(2026, 11, 9, 1, 2, 3, 123456, tzinfo=UTC),
                )
            )
    with database.kw["bind"].begin() as connection:
        snapshot = capture(connection)
        rows = {row["id"]: row for row in snapshot["tables"]["food_lots"]["rows"]}
        assert rows["sql_null"]["nutrition"] is None
        assert rows["json_null"]["nutrition"] == {"json_value": None}
        validate(snapshot)
        result = apply_snapshot(connection, snapshot, digest(snapshot))
        assert result["verified"] and result["before"] == result["after"]
    with database() as db:
        row = db.get(FoodLot, "json_null")
        assert row.quantity == Decimal("12.5000")
        assert row.stored_at.microsecond == 123456 and row.name == "苹果🍎"


def test_changed_target_refuses_import_without_deleting_any_rows(database, identities):
    with database.kw["bind"].connect() as connection:
        snapshot = capture(connection)
    with database.begin() as db:
        db.get(Household, identities["first"]).name = "修改后保留"
    with (
        pytest.raises(ValueError, match="Target changed"),
        database.kw["bind"].begin() as connection,
    ):
        apply_snapshot(connection, snapshot, digest(snapshot))
    with database() as db:
        assert db.get(Household, identities["first"]).name == "修改后保留"


def test_constraint_failure_rolls_back_deleted_and_reinserted_rows(database, identities):
    with database.begin() as db:
        db.add(FoodLot(id="keep", household_id=identities["first"], name="保留", category="snack"))
    with database.kw["bind"].connect() as connection:
        snapshot = capture(connection)
    bad = deepcopy(snapshot)
    bad["tables"]["food_lots"]["rows"][0]["category"] = "FRESH"
    with pytest.raises(IntegrityError), database.kw["bind"].begin() as connection:
        apply_snapshot(connection, bad, digest(snapshot))
    with database.kw["bind"].connect() as connection:
        assert digest(capture(connection)) == digest(snapshot)
        assert connection.scalar(select(FoodLot.category).where(FoodLot.id == "keep")) == "snack"


def test_unknown_table_and_naive_time_are_rejected_before_import(database):
    with database.kw["bind"].connect() as connection:
        snapshot = capture(connection)
    snapshot["tables"]["unregistered_table"] = {}
    with pytest.raises(ValueError, match="exactly"):
        validate(snapshot)
    with pytest.raises(ValueError, match="timezone"):
        decode_value(FoodLot.__table__.c.stored_at, "2026-11-09T00:00:00")
