"""Workspace-only PostgreSQL ZIP lifecycle; no Windows service or PATH changes."""

import argparse
import os
import subprocess
import urllib.request
import zipfile

from dotenv import dotenv_values
from sqlalchemy.engine import make_url

from app.core.config import BACKEND_ROOT
from scripts.provision_postgres import provision

ARCHIVE_URL = "https://get.enterprisedb.com/postgresql/postgresql-17.11-5-windows-x64-binaries.zip"
STATE = BACKEND_ROOT / ".local"
INSTALL = STATE / "postgres-17.11-5"
DATA = STATE / "postgres-data"


def run(*args, check=True):
    return subprocess.run(
        [str(arg) for arg in args],
        check=check,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["Install", "Start", "Stop", "Status"])
    args = parser.parse_args()
    STATE.mkdir(exist_ok=True)
    binary = INSTALL / "pgsql" / "bin"
    if args.action == "Install":
        archive = STATE / "postgresql-17.11-5-windows-x64-binaries.zip"
        if not archive.exists():
            temporary = archive.with_suffix(".partial")
            urllib.request.urlretrieve(ARCHIVE_URL, temporary)
            temporary.replace(archive)
        with zipfile.ZipFile(archive) as bundle:
            if bundle.testzip() is not None:
                raise ValueError("PostgreSQL archive CRC check failed")
            for name in bundle.namelist():
                if not (INSTALL / name).resolve().is_relative_to(INSTALL.resolve()):
                    raise ValueError("Archive path escapes the workspace installation")
            if not (binary / "pg_ctl.exe").exists():
                bundle.extractall(INSTALL)
        print("Official EDB ZIP extracted under .local; no system service installed.")
        return
    if not (binary / "pg_ctl.exe").exists():
        parser.error("Run Install first")
    if args.action in {"Status", "Stop"}:
        if not (DATA / "PG_VERSION").exists():
            print("Workspace PostgreSQL has not been initialized.")
            return
        command = "status" if args.action == "Status" else "stop"
        run(
            binary / "pg_ctl.exe",
            "-D",
            DATA,
            command,
            *(["-m", "fast", "-w"] if command == "stop" else []),
            check=False,
        )
        return
    values = dotenv_values(BACKEND_ROOT / ".env")
    url = make_url(values["AF_DATABASE_URL"])
    if (
        values.get("AF_ENV") != "local"
        or url.drivername != "postgresql+psycopg"
        or url.host != "127.0.0.1"
    ):
        parser.error("Start requires loopback local PostgreSQL settings")
    if not (DATA / "PG_VERSION").exists():
        secret = STATE / "postgres-init-password"
        descriptor = os.open(secret, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as output:
                output.write(values["POSTGRES_PASSWORD"])
            run(
                binary / "initdb.exe",
                "-D",
                DATA,
                "-U",
                "postgres",
                "--encoding=UTF8",
                "--locale=C",
                "--auth=scram-sha-256",
                f"--pwfile={secret}",
            )
        finally:
            secret.unlink(missing_ok=True)
    status = run(binary / "pg_ctl.exe", "-D", DATA, "status", check=False)
    if status.returncode != 0:
        options = f"-h 127.0.0.1 -p {url.port or 5433} -c timezone=UTC"
        run(
            binary / "pg_ctl.exe",
            "-D",
            DATA,
            "-l",
            STATE / "postgres.log",
            "-o",
            options,
            "-w",
            "start",
        )
    provision()


if __name__ == "__main__":
    main()
