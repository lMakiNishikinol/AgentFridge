"""Offline B/C contract smoke check. No Agent, model, MCP server or network execution."""

import argparse
import json
import sys
from pathlib import Path

from fridge_bridge.business import (
    BUSINESS_INPUTS,
    WIRE_INPUTS,
    WIRE_OUTPUTS,
    ProposalCreate,
    ToolCheckpoint,
    prepare_tool_call,
    validate_business_result,
    validate_result_binding,
)
from fridge_bridge.contracts import ROLE_TOOLS, WRITE_TOOLS, digest
from fridge_bridge.runtime import RUNTIME_INPUTS, RUNTIME_OUTPUTS, correlate_runtime
from fridge_bridge.vision import validate_observation
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_FIXTURES = ROOT / "packages/bridge-contracts/fixtures"
DEFAULT_CATALOG = ROOT / "packages/bridge-contracts/schemas/business_v0.2.json"


def check_handoff(
    *, role: str, fixtures_dir: Path = DEFAULT_FIXTURES, catalog_path: Path = DEFAULT_CATALOG
) -> dict:
    if role not in {"B", "C", "all"}:
        raise ValueError("Unknown handoff role")
    if sys.version_info[:2] != (3, 12):
        raise ValueError("The shared package requires Python 3.12")
    packets = json.loads((fixtures_dir / "business_v0.2.json").read_text(encoding="utf-8"))
    runtime_packets = json.loads((fixtures_dir / "handoff_v0.2.json").read_text(encoding="utf-8"))
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    if catalog["runtime_bindings"] != {
        key: model.__name__ for key, model in RUNTIME_INPUTS.items()
    }:
        raise ValueError("Runtime input registry is stale")
    if catalog["runtime_outputs"] != {
        key: model.__name__ for key, model in RUNTIME_OUTPUTS.items()
    }:
        raise ValueError("Runtime output registry is stale")
    if catalog["http_routes_registered"] or any(
        b["enabled"] for b in catalog["reserved_http_bindings"]
    ):
        raise ValueError("A reservation was incorrectly marked enabled")

    # 交付包只覆盖对外的 business-0.2 工具；夜间读是私有 connector 能力（见
    # fridge_bridge.night_transport），不在 packets 的 tool_inputs 里，也就不在这里核对。
    role_tools = ROLE_TOOLS["planner"] if role == "B" else set(BUSINESS_INPUTS)
    tools = {tool for tool in role_tools if tool in BUSINESS_INPUTS}
    checked = []
    for tool in sorted(tools):
        call = prepare_tool_call(
            tool,
            packets["tool_inputs"][tool],
            execution_id="fixture_execution",
            operation_id="fixture_operation" if tool in WRITE_TOOLS else None,
        )
        checkpoint = ToolCheckpoint(
            tool=tool, call=call, call_hash=digest(call.model_dump(mode="json"))
        )
        restored = ToolCheckpoint.model_validate_json(checkpoint.model_dump_json())
        if restored != checkpoint:
            raise ValueError("Checkpoint identity changed")
        result = validate_business_result(
            tool,
            {
                "ok": True,
                "request_id": "fixture_request",
                "error": None,
                "data": packets["tool_outputs"][tool],
            },
            request_id="fixture_request",
        )
        validate_result_binding(tool, call, result, context_id="context_1")
        for key, model in (
            ("model_input", BUSINESS_INPUTS[tool]),
            ("wire_input", WIRE_INPUTS[tool]),
            ("wire_output", WIRE_OUTPUTS[tool]),
        ):
            if catalog["tools"][tool][key] != model.model_json_schema():
                raise ValueError("Tool schema is stale")
        checked.append(tool)

    for case in packets["negative_tool_inputs"]:
        try:
            BUSINESS_INPUTS[case["tool"]].model_validate(case["business"])
        except ValidationError:
            continue
        raise ValueError("An invalid shared tool packet was accepted")
    for name in ("health_proposal", "night_proposal"):
        ProposalCreate.model_validate(packets[name])

    selected = ["R01", "R02"] if role == "B" else ["R02", "review", "night"]
    if role == "all":
        selected = list(RUNTIME_INPUTS)
    for name in selected:
        for model in (RUNTIME_INPUTS[name], RUNTIME_OUTPUTS[name]):
            if catalog["schemas"][model.__name__] != model.model_json_schema():
                raise ValueError("Runtime schema is stale")
        packet = runtime_packets["runtime"][name]
        request = RUNTIME_INPUTS[name].model_validate(packet["request"])
        response = RUNTIME_OUTPUTS[name].model_validate(packet["response"])
        if name == "R01":
            validate_observation(request, response)
        else:
            correlate_runtime(request, response)

    return {
        "mode": "offline_contract_check",
        "role": role,
        "contract_version": catalog["contract_version"],
        "contract_ready": True,
        "cloud_e2e_ready": False,
        "runtime_cases": selected,
        "tools_checked": checked,
        "negative_tool_cases": len(packets["negative_tool_inputs"]),
        "external_requests": 0,
        "notice": (
            "MCP/relay/connector integration is required for live tools; "
            "fixtures are not live results."
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role", choices=["B", "C", "all"], default="all")
    parser.add_argument("--fixtures-dir", type=Path, default=DEFAULT_FIXTURES)
    parser.add_argument("--catalog", type=Path, default=DEFAULT_CATALOG)
    args = parser.parse_args()
    try:
        report = check_handoff(
            role=args.role, fixtures_dir=args.fixtures_dir, catalog_path=args.catalog
        )
    except (ValueError, OSError, KeyError):
        # Validation error objects can contain packet values; only emit a safe summary.
        print(
            json.dumps(
                {
                    "mode": "offline_contract_check",
                    "contract_ready": False,
                    "cloud_e2e_ready": False,
                    "error": (
                        "Check Python 3.12, the complete checkout, shared package and fixtures."
                    ),
                }
            )
        )
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
