"""Export business reservations separately from the enabled Web OpenAPI."""

import argparse
import json

from fridge_bridge import business, lifecycle, runtime, vision
from fridge_bridge import edge as devices
from fridge_bridge.contracts import DTO

from app.core.config import BACKEND_ROOT


def contract_document():
    bindings = [
        (
            "POST",
            "/food-events/{event_id}/reshoot",
            "user",
            "ReshootMetadata",
            "EventAccepted",
        ),
        ("POST", "/chat/requests", "user", "ChatRequest", "ChatAccepted"),
        ("GET", "/meal-candidates", "user", "PageQuery", "CandidateList"),
        (
            "POST",
            "/meal-candidates/{candidate_id}/restore",
            "user",
            "CandidateAction",
            "CandidateRestored",
        ),
        ("GET", "/leftover-history", "user", "PageQuery", "HistoryList"),
        ("GET", "/leftover-history/{history_id}", "user", None, "LeftoverHistory"),
        ("PATCH", "/leftover-history/{history_id}", "user", "HistoryCorrection", "LeftoverHistory"),
        ("DELETE", "/leftover-history/{history_id}", "user", "HistoryDelete", None),
        ("GET", "/leftover-history/{history_id}/export", "user", None, "HistoryExport"),
    ]
    return {
        "contract_version": "business-0.2",
        "bridge_protocol": "0.1",
        "status": "partially_registered",
        "http_routes_registered": True,
        "registered_http_bindings": [
            {"method": method, "path": path, "auth": "user", "enabled": True}
            for method, path in [
                ("GET", "/api/v1/food-events"),
                ("GET", "/api/v1/proposals"),
                ("GET", "/api/v1/proposals/{result_ref}"),
                ("POST", "/api/v1/proposals/{result_ref}/confirm"),
                ("POST", "/api/v1/proposals/{result_ref}/reject"),
                ("GET", "/api/v1/experiments"),
                ("POST", "/api/v1/experiments"),
                ("GET", "/api/v1/experiments/{experiment_ref}"),
                ("POST", "/api/v1/experiments/{experiment_ref}/trials"),
                ("POST", "/api/v1/experiments/{experiment_ref}/ratings"),
                ("POST", "/api/v1/experiments/{experiment_ref}/promote"),
            ]
        ],
        "web_openapi_snapshot": "apps/backend/docs/openapi_v0.1.json",
        "schemas": {
            name: model.model_json_schema()
            for module in (business, lifecycle, runtime, devices, vision)
            for name, model in vars(module).items()
            if isinstance(model, type)
            and issubclass(model, DTO)
            and model.__module__ == module.__name__
        },
        "tools": {
            tool: {
                "model_input": business.BUSINESS_INPUTS[tool].model_json_schema(),
                "wire_input": business.WIRE_INPUTS[tool].model_json_schema(),
                "wire_output": business.WIRE_OUTPUTS[tool].model_json_schema(),
            }
            for tool in business.BUSINESS_INPUTS
        },
        "reserved_http_bindings": [
            {
                "method": method,
                "path": "/api/v1" + path,
                "auth": auth,
                "request_schema": request,
                "response_schema": response,
                "enabled": False,
            }
            for method, path, auth, request, response in bindings
        ],
        "runtime_bindings": {key: model.__name__ for key, model in runtime.RUNTIME_INPUTS.items()},
        "runtime_outputs": {key: model.__name__ for key, model in runtime.RUNTIME_OUTPUTS.items()},
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    content = json.dumps(contract_document(), ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    target = BACKEND_ROOT.parents[1] / "packages/bridge-contracts/schemas/business_v0.2.json"
    if args.check:
        if not target.exists() or target.read_text(encoding="utf-8") != content:
            raise SystemExit("Business reservation snapshot is stale")
        print("Business reservations and seven tool schemas match; HTTP remains disabled.")
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8", newline="\n")
        print("Exported business-0.2 reservations.")


if __name__ == "__main__":
    main()
