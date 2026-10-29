"""Exercise v1 -> v2 on the guarded isolated test database, including bad legacy rows."""

import os
from contextlib import contextmanager
from unittest.mock import patch

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import MetaData, Table, delete, inspect, text

from app.core.config import BACKEND_ROOT
from app.inventory.models import FoodLot
from app.jobs.models import Job

pytestmark = pytest.mark.mysql


def add_legacy(db, row):
    # Historical schemas intentionally lack newly mapped columns. Write only their own fields.
    if isinstance(row, FoodLot):
        table = Table("food_lots", MetaData(), autoload_with=db.bind)
        db.execute(
            table.insert().values(
                id=row.id,
                household_id=row.household_id,
                name=row.name,
                category=row.category,
                version=0,
                information_gaps=[],
                risk_state="unknown",
            )
        )
    else:
        db.add(row)


@contextmanager
def migration_commands(settings):
    with patch.dict(
        os.environ, {"AF_DATABASE_URL": settings.database_url.get_secret_value(), "AF_ENV": "test"}
    ):
        yield Config(str(BACKEND_ROOT / "alembic.ini"))


def test_empty_isolated_database_upgrades_through_both_revisions(database, mysql_settings):
    # The database fixture validates the _test suffix and has removed all fixture business rows.
    with migration_commands(mysql_settings) as config:
        try:
            command.downgrade(config, "base")
            with database() as db:
                assert "food_lots" not in inspect(db.bind).get_table_names()
            command.upgrade(config, "head")
            with database() as db:
                assert (
                    db.scalar(text("SELECT version_num FROM alembic_version"))
                    == ScriptDirectory.from_config(config).get_current_head()
                )
                assert "jobs" in inspect(db.bind).get_table_names()
        finally:
            command.upgrade(config, "head")


def test_valid_existing_rows_survive_upgrade_and_constraint_only_downgrade(
    database, identities, mysql_settings
):
    lot_id, job_id = "lot_legacy_kept", "job_legacy_kept"
    with migration_commands(mysql_settings) as config:
        try:
            command.downgrade(config, "20261027_0001")
            with database.begin() as db:
                add_legacy(
                    db,
                    FoodLot(
                        id=lot_id,
                        household_id=identities["first"],
                        name="原有未登记食品",
                        category="snack",
                    ),
                )
                db.add(
                    Job(
                        id=job_id,
                        household_id=identities["first"],
                        request_id="req_legacy",
                        kind="migration_probe",
                        dedupe_key="migration_kept",
                        state="waiting_user",
                    )
                )
            command.upgrade(config, "head")
            command.downgrade(config, "20261027_0001")
            command.upgrade(config, "head")
            with database() as db:
                assert db.get(FoodLot, lot_id).name == "原有未登记食品"
                assert db.get(FoodLot, lot_id).category == "snack"
                assert db.get(Job, job_id).state == "waiting_user"
        finally:
            command.upgrade(config, "head")


@pytest.mark.parametrize("kind", ["category", "state"])
def test_noncanonical_legacy_rows_stop_upgrade_before_either_constraint_changes(
    database, identities, mysql_settings, kind
):
    with migration_commands(mysql_settings) as config:
        try:
            command.downgrade(config, "20261027_0001")
            if kind == "category":
                row = FoodLot(
                    id="lot_legacy_bad",
                    household_id=identities["first"],
                    name="迁移边界样例",
                    category="FRESH",
                )
            else:
                row = Job(
                    id="job_legacy_bad",
                    household_id=identities["first"],
                    request_id="req_bad",
                    kind="migration_probe",
                    dedupe_key="migration_bad",
                    state="RUNNING",
                )
            with database.begin() as db:
                add_legacy(db, row)
            with pytest.raises(RuntimeError, match="noncanonical row"):
                command.upgrade(config, "head")
            with database() as db:
                assert db.scalar(text("SELECT version_num FROM alembic_version")) == "20261027_0001"
                table = "food_lots" if kind == "category" else "jobs"
                assert db.scalar(
                    text(f"SELECT {kind} FROM {table} WHERE id=:id"), {"id": row.id}
                ) in {"FRESH", "RUNNING"}
                constraints = db.scalars(
                    text(
                        "SELECT CHECK_CLAUSE FROM information_schema.CHECK_CONSTRAINTS "
                        "WHERE CONSTRAINT_SCHEMA=DATABASE() AND CONSTRAINT_NAME IN "
                        "('ck_food_lots_category_valid','ck_jobs_state_valid')"
                    )
                ).all()
                assert len(constraints) == 2
                assert all("cast" not in expression.lower() for expression in constraints)
        finally:
            # Remove only this test's deliberately invalid records, then restore the current head.
            with database.begin() as db:
                db.execute(delete(FoodLot).where(FoodLot.id == "lot_legacy_bad"))
                db.execute(delete(Job).where(Job.id == "job_legacy_bad"))
            command.upgrade(config, "head")
