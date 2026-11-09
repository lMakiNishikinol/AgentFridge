"""This suite is offline. Any accidental real database connection is a test failure."""

import pytest
from sqlalchemy.engine import Engine


@pytest.fixture(autouse=True)
def forbid_database_connections(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("OFFLINE_SUITE_FORBIDS_DATABASE_CONNECTIONS")

    monkeypatch.setattr(Engine, "connect", forbidden)
    import psycopg

    monkeypatch.setattr(psycopg, "connect", forbidden)


@pytest.fixture
def view_v2():
    import json
    from pathlib import Path

    path = Path(__file__).parent / "fixtures/a_frozen_v2.json"
    return json.loads(path.read_text(encoding="utf-8"))["data_view"]
