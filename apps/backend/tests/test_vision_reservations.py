import asyncio
from copy import deepcopy

import pytest
from pydantic import ValidationError

from app.core.errors import AppError
from app.devices.contracts import DeviceBinding, EdgeEventMetadata
from app.devices.ports import DisabledEdgeEventReceiver
from app.vision.contracts import VisionObservation, VisionRequest, validate_observation
from app.vision.ports import DisabledVisionModel
from scripts.export_integration_contracts import contract_document


def event_payload():
    return {
        "event_id": "evt_unknown_motion",
        "occurred_at": "2026-10-28T12:00:00+08:00",
        "direction": "ambiguous",
        "direction_state": "ambiguous",
        "evidence": {"motion_observed": True, "zones": ["gate", "inside"]},
        "frames": [
            {
                "frame_id": "frame_1",
                "captured_at": "2026-10-28T12:00:00+08:00",
                "width": 1920,
                "height": 1080,
                "media_type": "image/jpeg",
                "byte_size": 100,
                "sha256": "0" * 64,
                "detections": [],
            }
        ],
    }


def vision_request():
    return VisionRequest(
        request_id="req_1",
        task_id="job_1",
        event_id="evt_1",
        observed_event_version=2,
        inference_run_id="infer_1",
        images=[{"frame_id": "frame_1", "media_ref": "media_1", "sha256": "0" * 64}],
    )


def observation_payload():
    return {
        "event_id": "evt_1",
        "observed_event_version": 2,
        "inference_run_id": "infer_1",
        "state": "needs_input",
        "items": [
            {
                "name": None,
                "category": "unknown",
                "evidence_frame_ids": ["frame_1"],
                "information_gaps": ["name", "quantity"],
            }
        ],
        "missing_fields": ["name"],
        "provider_ref": "fixture_only",
        "provider_version": "test",
        "completed_at": "2026-10-28T12:01:00+08:00",
    }


def test_unknown_motion_is_not_filtered_by_detector_labels():
    event = EdgeEventMetadata.model_validate(event_payload())
    assert event.evidence.motion_observed and event.frames[0].detections == []


def test_initial_event_and_r01_reject_two_distinct_images():
    event = event_payload()
    event["frames"].append({**event["frames"][0], "frame_id": "frame_2"})
    with pytest.raises(ValidationError):
        EdgeEventMetadata.model_validate(event)
    request = vision_request().model_dump()
    request["images"].append({**request["images"][0], "frame_id": "frame_2"})
    with pytest.raises(ValidationError):
        VisionRequest.model_validate(request)


@pytest.mark.parametrize("field", ["household_id", "device_id", "model_url", "items"])
def test_edge_payload_cannot_supply_authority_or_semantic_identity(field):
    with pytest.raises(ValidationError):
        EdgeEventMetadata.model_validate({**event_payload(), field: "untrusted"})


@pytest.mark.parametrize(
    "case", ["naive_time", "oversize", "duplicate_frame", "direction", "box", "nan"]
)
def test_invalid_edge_evidence_is_rejected(case):
    payload = deepcopy(event_payload())
    if case == "naive_time":
        payload["occurred_at"] = "2026-10-28T12:00:00"
    elif case == "oversize":
        payload["frames"][0]["byte_size"] = 5 * 1024 * 1024 + 1
    elif case == "duplicate_frame":
        payload["frames"].append(deepcopy(payload["frames"][0]))
    elif case == "direction":
        payload["direction_state"] = "confirmed"
    else:
        payload["frames"][0]["detections"] = [
            {
                "box": {"x1": 0.8 if case == "box" else 0.1, "y1": 0.1, "x2": 0.5, "y2": 0.5},
                "confidence": float("nan") if case == "nan" else 0.5,
            }
        ]
    with pytest.raises(ValidationError):
        EdgeEventMetadata.model_validate(payload)


def test_open_food_names_and_unknown_measurements_are_preserved():
    payload = observation_payload()
    payload["state"] = "identified"
    payload["items"][0].update(name="未登记的新食品名称", category="snack")
    observation = validate_observation(vision_request(), VisionObservation.model_validate(payload))
    assert observation.items[0].quantity is None
    assert observation.items[0].name == "未登记的新食品名称"


@pytest.mark.parametrize(
    "field,value",
    [("event_id", "evt_other"), ("observed_event_version", 1), ("inference_run_id", "infer_other")],
)
def test_result_correlation_is_not_replaceable(field, value):
    observation = VisionObservation.model_validate({**observation_payload(), field: value})
    with pytest.raises(ValueError):
        validate_observation(vision_request(), observation)


def test_result_cannot_reference_an_unrequested_frame():
    payload = observation_payload()
    payload["items"][0]["evidence_frame_ids"] = ["frame_other"]
    with pytest.raises(ValueError):
        validate_observation(vision_request(), VisionObservation.model_validate(payload))


@pytest.mark.parametrize("quantity", ["0", "-1", "1e2", 1.2])
def test_recognition_quantities_are_positive_decimal_strings(quantity):
    payload = observation_payload()
    payload["items"][0].update(quantity=quantity, unit="g")
    with pytest.raises(ValidationError):
        VisionObservation.model_validate(payload)


def test_reserved_implementations_fail_without_creating_an_acceptance():
    with pytest.raises(AppError) as first:
        DisabledEdgeEventReceiver().receive(
            binding=DeviceBinding(device_id="device_1", household_id="home_1"),
            metadata=EdgeEventMetadata.model_validate(event_payload()),
            files=[],
            idempotency_key="action_1",
        )
    assert first.value.status == 503
    with pytest.raises(AppError) as second:
        asyncio.run(DisabledVisionModel().recognize(vision_request()))
    assert second.value.status == 503


def test_reserved_contracts_do_not_change_the_implemented_http_surface(unit_client):
    paths = unit_client.get("/openapi.json").json()["paths"]
    assert len(paths) == 24 and sum(len(operations) for operations in paths.values()) == 26
    assert "/api/v1/food-events" not in paths and "/mcp" not in paths
    assert contract_document()["http_routes_registered"] is False
