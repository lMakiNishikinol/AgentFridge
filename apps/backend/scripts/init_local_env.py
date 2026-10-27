import argparse
import json
import os
import secrets

from app.core.config import BACKEND_ROOT


def main():
    parser = argparse.ArgumentParser(description="Create a local .env without printing secrets")
    parser.add_argument("--port", type=int, default=3307)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("--port must be between 1024 and 65535")
    target = BACKEND_ROOT / ".env"
    if target.exists():
        parser.exit(message=".env already exists; it was not changed.\n")
    password = secrets.token_urlsafe(32)
    values = {
        "AF_ENV": "local",
        "AF_DATABASE_URL": f"mysql+pymysql://agentfridge:{password}@127.0.0.1:{args.port}/agentfridge?charset=utf8mb4",
        "AF_TEST_DATABASE_URL": f"mysql+pymysql://agentfridge:{password}@127.0.0.1:{args.port}/agentfridge_test?charset=utf8mb4",
        "AF_ALLOWED_ORIGINS": json.dumps(["http://localhost:5173", "http://127.0.0.1:5173"]),
        "AF_ALLOWED_HOSTS": json.dumps(["localhost", "127.0.0.1"]),
        "AF_COOKIE_SECURE": "false",
        "AF_SEED_ACCOUNT": "demo",
        "AF_SEED_PASSWORD": secrets.token_urlsafe(24),
        "AF_MYSQL_PORT": str(args.port),
        "MYSQL_PASSWORD": password,
        "MYSQL_ROOT_PASSWORD": secrets.token_urlsafe(32),
    }
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as output:
        output.write("# Local secrets; ignored by Git. Never share this file.\n")
        output.writelines(f"{key}={value}\n" for key, value in values.items())
    print("Created apps/backend/.env; credentials were not printed. Existing files were preserved.")


if __name__ == "__main__":
    main()
