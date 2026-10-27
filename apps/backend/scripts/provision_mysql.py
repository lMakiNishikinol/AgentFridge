"""Provision/stop only the workspace-owned portable MySQL, without exposing CLI secrets."""

import argparse
import os
import time

import pymysql
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import text

from app.core.config import BACKEND_ROOT, Settings
from app.db.session import create_database


class BootstrapSecrets(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BACKEND_ROOT / ".env", extra="ignore", hide_input_in_errors=True
    )
    mysql_password: SecretStr
    mysql_root_password: SecretStr


def write_init():
    settings = Settings()
    if settings.env != "local":
        raise ValueError("Portable provisioning is restricted to AF_ENV=local")
    secrets = BootstrapSecrets()

    def quote(value):
        return "'" + pymysql.converters.escape_string(value) + "'"

    root = quote(secrets.mysql_root_password.get_secret_value())
    password = quote(secrets.mysql_password.get_secret_value())
    statements = [
        f"ALTER USER 'root'@'localhost' IDENTIFIED BY {root};",
        "CREATE DATABASE IF NOT EXISTS agentfridge "
        "CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;",
        "CREATE DATABASE IF NOT EXISTS agentfridge_test "
        "CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;",
        f"CREATE USER IF NOT EXISTS 'agentfridge'@'localhost' IDENTIFIED BY {password};",
        "GRANT ALL PRIVILEGES ON agentfridge.* TO 'agentfridge'@'localhost';",
        "GRANT ALL PRIVILEGES ON agentfridge_test.* TO 'agentfridge'@'localhost';",
    ]
    path = BACKEND_ROOT / ".local" / "mysql-init.sql"
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as output:
        output.write("\n".join(statements) + "\n")


def wait_ready():
    settings = Settings()
    engine, _ = create_database(settings)
    deadline = time.monotonic() + 45
    try:
        while time.monotonic() < deadline:
            try:
                with engine.connect() as db:
                    db.execute(text("SELECT 1"))
                return
            except Exception:
                time.sleep(0.25)
        raise SystemExit("Local MySQL did not become ready; inspect .local/mysql-error.log locally")
    finally:
        engine.dispose()


def shutdown():
    from sqlalchemy.engine import make_url

    settings = Settings()
    if settings.env != "local":
        raise ValueError("Portable shutdown is restricted to AF_ENV=local")
    url = make_url(settings.database_url.get_secret_value())
    if url.host not in {"127.0.0.1", "localhost"}:
        raise ValueError("Portable shutdown only supports loopback MySQL")
    secrets = BootstrapSecrets()
    with (
        pymysql.connect(
            host=url.host,
            port=url.port or 3307,
            user="root",
            password=secrets.mysql_root_password.get_secret_value(),
            connect_timeout=5,
        ) as connection,
        connection.cursor() as cursor,
    ):
        cursor.execute("SHUTDOWN")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["write-init", "wait", "stop"])
    action = parser.parse_args().action
    {"write-init": write_init, "wait": wait_ready, "stop": shutdown}[action]()


if __name__ == "__main__":
    main()
