import argparse
import json

from app.application import create_app
from app.core.config import BACKEND_ROOT


def main():
    parser = argparse.ArgumentParser(description="Export only implemented API routes")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    schema = create_app(configure_logs=False).openapi()
    target = BACKEND_ROOT / "docs" / "openapi_v0.1.json"
    content = json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if args.check:
        if not target.exists() or target.read_text(encoding="utf-8") != content:
            raise SystemExit("OpenAPI snapshot is missing or stale; export it again")
        print("OpenAPI snapshot matches implemented routes.")
    else:
        target.write_text(content, encoding="utf-8", newline="\n")
        print("Exported apps/backend/docs/openapi_v0.1.json (implemented routes only).")


if __name__ == "__main__":
    main()
