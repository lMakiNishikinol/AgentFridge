"""Export reserved boundary schemas separately from implemented HTTP OpenAPI."""

import argparse
import json

from app.core.config import BACKEND_ROOT
from app.devices.contracts import EdgeEventMetadata, EventAccepted
from app.vision.contracts import VisionObservation, VisionRequest


def contract_document():
    return {
        "contract_version": "vision-reservation-0.1",
        "status": "reserved_not_enabled",
        "http_routes_registered": False,
        "reserved_http_binding": {
            "method": "POST",
            "path": "/api/v1/food-events",
            "content_type": "multipart/form-data",
            "metadata": "EdgeEventMetadata JSON",
            "files": "one cropped object image matched by frame_id",
        },
        "schemas": {
            model.__name__: model.model_json_schema()
            for model in (
                EdgeEventMetadata,
                EventAccepted,
                VisionRequest,
                VisionObservation,
            )
        },
    }


def main():
    parser = argparse.ArgumentParser(
        description="Export disabled device/vision integration contracts"
    )
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    content = json.dumps(contract_document(), ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    target = BACKEND_ROOT / "docs" / "vision_reserved_contracts_v0.1.json"
    if args.check:
        if not target.exists() or target.read_text(encoding="utf-8") != content:
            raise SystemExit("Reserved integration schema snapshot is stale")
        print("Reserved integration schemas match; no HTTP endpoints were registered.")
    else:
        target.write_text(content, encoding="utf-8", newline="\n")
        print("Exported reserved integration schemas (not implemented HTTP routes).")


if __name__ == "__main__":
    main()
