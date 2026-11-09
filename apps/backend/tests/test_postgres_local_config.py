"""PostgreSQL-only initialization preserves existing files and keeps secrets private."""

import sys

import pytest
from dotenv import dotenv_values
from sqlalchemy.engine import make_url

from scripts import init_postgres_env


def local_paths(tmp_path, monkeypatch):
    backend = tmp_path / "apps/backend"
    backend.mkdir(parents=True)
    (backend.parent / "relay").mkdir()
    monkeypatch.setattr(init_postgres_env, "BACKEND_ROOT", backend)
    monkeypatch.setattr(sys, "argv", ["init_local_env"])
    return backend, backend.parent / "relay"


def test_fresh_postgres_configuration_is_private_and_idempotent(tmp_path, monkeypatch, capsys):
    backend, relay = local_paths(tmp_path, monkeypatch)
    init_postgres_env.main()
    before = (backend / ".env").read_bytes()
    values = dotenv_values(backend / ".env")
    relay_values = dotenv_values(relay / ".env")
    assert make_url(values["AF_DATABASE_URL"]).drivername == "postgresql+psycopg"
    assert make_url(relay_values["AF_RELAY_DATABASE_URL"]).database == "agentfridge_relay"
    assert (
        make_url(values["AF_DATABASE_URL"]).password
        != make_url(relay_values["AF_RELAY_DATABASE_URL"]).password
    )
    with pytest.raises(SystemExit) as stopped:
        init_postgres_env.main()
    assert stopped.value.code == 0 and (backend / ".env").read_bytes() == before
    output = capsys.readouterr()
    assert values["POSTGRES_PASSWORD"] not in output.out + output.err


def test_existing_relay_credentials_are_preserved(tmp_path, monkeypatch):
    backend, relay = local_paths(tmp_path, monkeypatch)
    original = "AF_RELAY_DATABASE_URL=postgresql+psycopg://agentfridge_relay:private-password@127.0.0.1:5433/agentfridge_relay\n"
    (relay / ".env").write_text(original, encoding="utf-8")
    init_postgres_env.main()
    assert (relay / ".env").read_text(encoding="utf-8") == original
    assert dotenv_values(backend / ".env")["AF_LOCAL_RELAY_PASSWORD"] == "private-password"


def test_unsupported_configuration_is_never_overwritten(tmp_path, monkeypatch, capsys):
    backend, _ = local_paths(tmp_path, monkeypatch)
    original = "AF_DATABASE_URL=unsupported://private-password\n"
    (backend / ".env").write_text(original, encoding="utf-8")
    with pytest.raises(SystemExit) as stopped:
        init_postgres_env.main()
    assert stopped.value.code == 2 and (backend / ".env").read_text(encoding="utf-8") == original
    output = capsys.readouterr()
    assert "private-password" not in output.out + output.err
