"""PostgreSQL migration and data semantics against a guarded, disposable database."""

import os
from datetime import UTC, datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError

from app.core.config import BACKEND_ROOT
from app.db.models import migration_metadata
from app.inventory.models import FoodLot
from app.sessions.models import LoginBucket, User
from app.sessions.repository import increment_bucket

pytestmark = pytest.mark.postgres


def test_empty_database_upgrade_downgrade_and_metadata_match(database, postgres_settings):
    with patch.dict(
        os.environ,
        {"AF_DATABASE_URL": postgres_settings.database_url.get_secret_value(), "AF_ENV": "test"},
    ):
        config = Config(str(BACKEND_ROOT / "alembic.ini"))
        try:
            command.downgrade(config, "base")
            with database() as db:
                assert "food_lots" not in inspect(db.bind).get_table_names()
            command.upgrade(config, "head")
            command.check(config)
            with database() as db:
                assert (
                    db.scalar(text("SELECT version_num FROM alembic_version"))
                    == ScriptDirectory.from_config(config).get_current_head()
                )
                assert set(inspect(db.bind).get_table_names()) == set(
                    migration_metadata().tables
                ) | {"alembic_version"}
                assert db.scalar(text("SHOW server_encoding")) == "UTF8"
        finally:
            command.upgrade(config, "head")


@pytest.mark.parametrize("category", ["FRESH", "fresh ", "Fresh"])
def test_noncanonical_enum_rejected(database, identities, category):
    with pytest.raises(IntegrityError) as error, database.begin() as db:
        db.add(
            FoodLot(
                id="invalid_enum",
                household_id=identities["first"],
                name="枚举边界",
                category=category,
            )
        )
    assert error.value.orig.sqlstate == "23514"


def test_case_sensitive_unique_accounts_and_utc_instant(database, identities, credentials):
    with database.begin() as db:
        db.add(
            User(
                id="upper_account",
                household_id=identities["first"],
                account="Alice",
                password_hash=credentials[1],
            )
        )
        db.add(
            FoodLot(
                id="unicode_item",
                household_id=identities["first"],
                name="🍎 苹果",
                category="unknown",
                stored_at=datetime(
                    2026, 11, 9, 8, 0, 0, 123456, tzinfo=timezone(timedelta(hours=8))
                ),
            )
        )
    with database() as db:
        assert len(db.scalars(select(User).where(User.account.in_(["alice", "Alice"]))).all()) == 2
        row = db.get(FoodLot, "unicode_item")
        assert row.name == "🍎 苹果"
        assert row.stored_at == datetime(2026, 11, 9, 0, 0, 0, 123456, tzinfo=UTC)


def test_expired_login_bucket_resets_and_nonexpired_increments(database):
    stamp = datetime.now(UTC)
    with database.begin() as db:
        assert increment_bucket(db, "ip", "example", stamp, 10) == 1
        assert increment_bucket(db, "ip", "example", stamp + timedelta(seconds=1), 10) == 2
        assert increment_bucket(db, "ip", "example", stamp + timedelta(seconds=11), 10) == 1
    with database() as db:
        assert db.scalar(select(LoginBucket.attempts)) == 1
