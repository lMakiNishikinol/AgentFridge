import os
from unittest.mock import patch

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.engine import make_url

from app.application import create_app
from app.core.config import BACKEND_ROOT, Settings
from app.core.security import PASSWORD_HASHER, new_id
from app.db import models
from app.db.base import Base
from app.db.session import create_database
from app.sessions.models import Household, User

ORIGIN = "http://localhost:5173"


@pytest.fixture
def unit_settings():
    return Settings(
        _env_file=None,
        database_url="postgresql+psycopg://unused:unused@127.0.0.1:1/unused",
        env="test",
        allowed_hosts=["testserver"],
        allowed_origins=[ORIGIN],
        db_connect_timeout=1,
    )


@pytest.fixture
def unit_client(unit_settings):
    with TestClient(
        create_app(unit_settings, configure_logs=False), raise_server_exceptions=False
    ) as c:
        yield c


@pytest.fixture(scope="session")
def postgres_settings():
    settings = Settings()
    if settings.test_database_url is None:
        pytest.skip("AF_TEST_DATABASE_URL is not configured; real PostgreSQL tests were not run")
    raw = settings.test_database_url.get_secret_value()
    target = make_url(raw)
    if target.drivername != "postgresql+psycopg" or not (target.database or "").endswith("_test"):
        pytest.fail("Tests refuse to reset any database whose name does not end with _test")
    test_settings = Settings(
        _env_file=None,
        env="test",
        database_url=raw,
        allowed_hosts=["testserver", "127.0.0.1", "localhost"],
        allowed_origins=[ORIGIN],
        login_account_limit=100,
        login_ip_limit=1000,
        sse_poll_seconds=0.05,
        sse_max_connection_seconds=1,
    )
    # Use the real migration graph rather than metadata.create_all or SQLite.
    with patch.dict(os.environ, {"AF_DATABASE_URL": raw, "AF_ENV": "test"}):
        command.upgrade(Config(str(BACKEND_ROOT / "alembic.ini")), "head")
    return test_settings


@pytest.fixture
def database(postgres_settings):
    engine, sessions = create_database(postgres_settings)
    registered = {getattr(models, name).__table__ for name in models.__all__}
    try:
        with sessions.begin() as db:
            for table in reversed(Base.metadata.sorted_tables):
                # Tests may import draft models outside the migration registry.
                if table in registered:
                    db.execute(delete(table))
        yield sessions
    finally:
        engine.dispose()


@pytest.fixture(scope="session")
def credentials():
    password = "isolated-test-password-2026"
    return password, PASSWORD_HASHER.hash(password)


@pytest.fixture
def identities(database, credentials):
    _, encoded = credentials
    with database.begin() as db:
        first = Household(id=new_id("home"), name="测试家庭一")
        second = Household(id=new_id("home"), name="测试家庭二")
        db.add_all([first, second])
        db.flush()
        first_user = User(
            id=new_id("user"), household_id=first.id, account="alice", password_hash=encoded
        )
        second_user = User(
            id=new_id("user"), household_id=second.id, account="bob", password_hash=encoded
        )
        db.add_all([first_user, second_user])
        db.flush()
        result = {
            "first": first.id,
            "second": second.id,
            "alice": first_user.id,
            "bob": second_user.id,
        }
    return result


@pytest.fixture
def postgres_client(postgres_settings, identities):
    with TestClient(create_app(postgres_settings, configure_logs=False)) as client:
        yield client


@pytest.fixture
def logged_in(postgres_client, credentials):
    response = postgres_client.post(
        "/api/v1/session",
        headers={"Origin": ORIGIN},
        json={"account": "alice", "password": credentials[0]},
    )
    assert response.status_code == 201, response.text
    return postgres_client, response.json()["data"]
