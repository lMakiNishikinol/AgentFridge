import os
from unittest.mock import patch

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import delete
from sqlalchemy.engine import make_url

from relay_app.config import ROOT, Settings
from relay_app.db import Base, create_database


@pytest.fixture(scope="session")
def postgres_settings():
    configured = Settings()
    if configured.test_database_url is None:
        pytest.skip("AF_RELAY_TEST_DATABASE_URL is missing; relay PostgreSQL tests not run")
    raw = configured.test_database_url.get_secret_value()
    target = make_url(raw)
    if target.drivername != "postgresql+psycopg" or not (target.database or "").endswith(
        "_relay_test"
    ):
        pytest.fail("Relay tests refuse to reset a database without the _relay_test suffix")
    settings = configured.model_copy(
        update={
            "env": "test",
            "database_url": configured.test_database_url,
            "allowed_hosts": ["testserver", "127.0.0.1", "localhost"],
        }
    )
    with patch.dict(os.environ, {"AF_RELAY_DATABASE_URL": raw, "AF_RELAY_ENV": "test"}):
        command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
    return settings


@pytest.fixture
def postgres_database(postgres_settings):
    engine, sessions = create_database(postgres_settings)
    with sessions.begin() as db:
        for table in reversed(Base.metadata.sorted_tables):
            db.execute(delete(table))
    try:
        yield sessions
    finally:
        engine.dispose()
