"""Conformance regression for the B/C checkout and shared-package-only smoke check."""

import importlib.util
import json
from copy import deepcopy
from pathlib import Path

import pytest
from fridge_bridge.edge import EdgeEventMetadata
from fridge_bridge.runtime import RUNTIME_INPUTS, RUNTIME_OUTPUTS, EntryResponse
from fridge_bridge.vision import VisionRequest
from pydantic import ValidationError

from app.devices.contracts import EdgeEventMetadata as BackendEvent
from app.vision.contracts import VisionRequest as BackendVision
from scripts.export_business_contracts import contract_document

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location(
    "bc_check", ROOT / "apps/agents/scripts/check_handoff.py"
)
handoff = importlib.util.module_from_spec(spec)
spec.loader.exec_module(handoff)


def test_vision_and_edge_types_are_the_same_without_copying_the_backend():
    assert BackendEvent is EdgeEventMetadata and BackendVision is VisionRequest
    assert VisionRequest.__module__ == "fridge_bridge.vision"


def test_runtime_ids_match_the_original_interface_specification():
    catalog = contract_document()
    assert catalog["runtime_bindings"] == {
        "R01": "VisionRequest",
        "R02": "PlannerRequest",
        "review": "ReviewerRequest",
        "night": "NightRequest",
    }
    assert RUNTIME_INPUTS["R01"] is VisionRequest
    assert RUNTIME_OUTPUTS["R02"] is EntryResponse


@pytest.mark.parametrize("role", ["B", "C", "all"])
def test_each_member_can_check_their_own_fixtures_without_claiming_cloud_success(role):
    report = handoff.check_handoff(role=role)
    assert report["contract_ready"] and not report["cloud_e2e_ready"]
    assert report["external_requests"] == 0


def test_handoff_rejects_catalog_route_number_drift(tmp_path):
    catalog = contract_document()
    catalog["runtime_bindings"]["R01"] = "PlannerRequest"
    target = tmp_path / "catalog.json"
    target.write_text(json.dumps(catalog), encoding="utf-8")
    with pytest.raises(ValueError, match="registry"):
        handoff.check_handoff(role="B", catalog_path=target)


def test_r02_output_includes_the_fields_needed_by_the_business_task():
    fixtures = json.loads(
        (ROOT / "packages/bridge-contracts/fixtures/handoff_v0.2.json").read_text(encoding="utf-8")
    )
    output = fixtures["runtime"]["R02"]["response"]
    parsed = EntryResponse.model_validate(output)
    assert parsed.domain == "health" and parsed.stage == "needs_input"
    for name in ("domain", "stage"):
        incomplete = deepcopy(output)
        incomplete.pop(name)
        with pytest.raises(ValidationError):
            EntryResponse.model_validate(incomplete)
    with pytest.raises(ValidationError):
        EntryResponse.model_validate(
            {**output, "state": "succeeded", "reply": None, "missing_fields": []}
        )
