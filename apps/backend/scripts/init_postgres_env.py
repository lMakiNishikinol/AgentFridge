"""Generate PostgreSQL-only local configuration without printing credentials."""

import argparse
import json
import os
import secrets

from dotenv import dotenv_values
from sqlalchemy.engine import URL, make_url

from app.core.config import BACKEND_ROOT


def write_private(path, values):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as output:
        output.write("# Local secrets; ignored by Git. Never share this file.\n")
        output.writelines(f"{key}={value}\n" for key, value in values.items())


def main():
    parser = argparse.ArgumentParser(description="Generate PostgreSQL credentials privately")
    parser.add_argument("--port", type=int, default=5433)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("--port must be between 1024 and 65535")
    target = BACKEND_ROOT / ".env"
    if target.exists():
        current = dotenv_values(target)
        if not (current.get("AF_DATABASE_URL") or "").startswith("postgresql+psycopg://"):
            parser.error(
                "Existing configuration uses an unsupported driver; preserved without changes"
            )
        parser.exit(message="PostgreSQL .env already exists; preserved.\n")
    relay = BACKEND_ROOT.parent / "relay" / ".env"
    relay_values = dotenv_values(relay) if relay.exists() else {}
    relay_password = secrets.token_urlsafe(32)
    if relay.exists():
        raw = relay_values.get("AF_RELAY_DATABASE_URL") or ""
        if not raw.startswith("postgresql+psycopg://"):
            parser.error("Existing relay configuration uses an unsupported driver; preserved")
        existing = make_url(raw)
        if existing.host == "127.0.0.1" and existing.port == args.port:
            relay_password = existing.password or relay_password
    password = secrets.token_urlsafe(32)

    def url(database, user, secret):
        return URL.create(
            "postgresql+psycopg",
            username=user,
            password=secret,
            host="127.0.0.1",
            port=args.port,
            database=database,
        ).render_as_string(hide_password=False)

    values = {
        "AF_ENV": "local",
        "AF_DATABASE_URL": url("agentfridge", "agentfridge", password),
        "AF_TEST_DATABASE_URL": url("agentfridge_test", "agentfridge", password),
        "AF_ALLOWED_ORIGINS": json.dumps(["http://localhost:5173", "http://127.0.0.1:5173"]),
        "AF_ALLOWED_HOSTS": json.dumps(["localhost", "127.0.0.1"]),
        "AF_COOKIE_SECURE": "false",
        "AF_SEED_ACCOUNT": "demo",
        "AF_SEED_PASSWORD": secrets.token_urlsafe(24),
        "AF_POSTGRES_PORT": str(args.port),
        "POSTGRES_PASSWORD": secrets.token_urlsafe(32),
        "AF_LOCAL_RELAY_PASSWORD": relay_password,
    }
    write_private(target, values)
    if not relay.exists():
        write_private(
            relay,
            {
                "AF_RELAY_ENV": "local",
                "AF_RELAY_DATABASE_URL": url(
                    "agentfridge_relay", "agentfridge_relay", relay_password
                ),
                "AF_RELAY_TEST_DATABASE_URL": url(
                    "agentfridge_relay_test", "agentfridge_relay", relay_password
                ),
                "AF_RELAY_LEASE_KEYS": json.dumps({"local-1": secrets.token_urlsafe(48)}),
            },
        )
    print("PostgreSQL local configuration created; no credentials were printed.")


if __name__ == "__main__":
    main()
