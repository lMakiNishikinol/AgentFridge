"""复用实际 edge 校验器，合成可解码 PNG；不导入 edge 发布运行时。"""

import importlib.util
import hashlib
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from PIL import Image

from fridge_agents.errors import AgentFailure
from fridge_agents.vision.edge_adapter import adapt_edge_packet
from fridge_agents.vision.graph import build_vision_agent
from test_vision import StubProvider, food_json


@pytest.fixture
def packet(workspace):
    default = Path(__file__).resolve().parents[3] / "apps/backend/edge/edge/contract.py"
    reference = Path(os.environ.get("AGENTFRIDGE_EDGE_CONTRACT", str(default)))
    spec = importlib.util.spec_from_file_location(
        "vision_edge_contract_reference", reference, submodule_search_locations=[str(reference.parent)],
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    root = workspace.root / "packet"
    root.mkdir()
    for name, size in [("crop", (12, 10)), ("origin", (24, 20))]:
        Image.new("RGB", size, "green").save(root / f"{name}.png")
    now = datetime(2026, 11, 15, tzinfo=UTC)
    material = module.EventMaterial(event_id="edge_event", occurred_at=now, direction="in",
        direction_state="confirmed", zones=("outside", "gate", "inside"), motion_observed=True,
        detector_version="stub", tracker_version="stub", crop_frame_id="crop", crop_captured_at=now,
        crop_width=12, crop_height=10, crop=(root / "crop.png").read_bytes(), origin_frame_id="origin",
        origin_captured_at=now, origin_width=24, origin_height=20, origin=(root / "origin.png").read_bytes(), media_type="image/png")
    metadata = module.build_metadata(material)
    source = dict(event_id="edge_event", direction="in", zones=["outside", "gate", "inside"],
                  crop_frame_id="crop", origin_frame_id="origin", extras={"fixture": True})
    for name, content in [("metadata", metadata), ("source", source)]:
        (root / f"{name}.json").write_text(json.dumps(content), encoding="utf-8")
    options = dict(workspace=workspace, binding=dict(request_id="request", task_id="task", event_id="edge_event",
        observed_event_version=3, inference_run_id="run"), crop_frame_id="crop",
        media_refs={"crop": "private_crop", "origin": "private_origin"}, validate_packet=module.validate_packet)
    return root, options


def test_edge_crop_runs_single_frame_graph_without_changing_packet(packet):
    root, options = packet
    before = {path.name: path.read_bytes() for path in root.iterdir()}
    value = adapt_edge_packet(root, **options)
    assert len(value.vision_input.request.images) == 1
    assert value.vision_input.request.images[0].frame_id == "crop"
    assert value.sidecar["source"]["origin_frame_id"] == "origin"
    provider = StubProvider(food_json())
    result = build_vision_agent(provider, options["workspace"]).invoke({"input": value.vision_input})["result"]
    assert result.error is None and provider.calls == 1
    assert result.response.observed_event_version == 3
    assert result.response.items[0].evidence_frame_ids == ["crop"]
    assert not value.sidecar["backend_acceptance_verified"]
    assert {path.name: path.read_bytes() for path in root.iterdir()} == before


@pytest.mark.parametrize("fault", ["binding", "version", "event", "media", "crop", "missing", "digest", "origin_digest", "candidate", "escape", "frame_escape", "outside", "source"])
def test_edge_adapter_rejects_bad_packages_before_model(packet, fault):
    root, options = packet
    if fault == "binding":
        del options["binding"]["task_id"]
    elif fault == "version":
        options["binding"]["observed_event_version"] = True
    elif fault == "event":
        options["binding"]["event_id"] = "another"
    elif fault == "media":
        del options["media_refs"]["origin"]
    elif fault == "crop":
        options["crop_frame_id"] = "origin"
    elif fault == "missing":
        (root / "crop.png").unlink()
    elif fault in {"digest", "origin_digest"}:
        (root / ("crop.png" if fault == "digest" else "origin.png")).write_bytes(b"changed")
    elif fault == "candidate":
        (root / "candidate.json").write_text("{}", encoding="utf-8")
    elif fault == "escape":
        options["media_refs"]["crop"] = "../bad"
    elif fault == "outside":
        root = options["workspace"].root.parent
    elif fault == "frame_escape":
        metadata_path, source_path = root / "metadata.json", root / "source.json"
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        source = json.loads(source_path.read_text(encoding="utf-8"))
        metadata["frames"][0]["frame_id"] = "../crop"
        source["crop_frame_id"] = options["crop_frame_id"] = "../crop"
        options["media_refs"]["../crop"] = options["media_refs"].pop("crop")
        metadata_path.write_text(json.dumps(metadata), encoding="utf-8")
        source_path.write_text(json.dumps(source), encoding="utf-8")
    else:
        (root / "source.json").write_text("{}", encoding="utf-8")
    with pytest.raises(AgentFailure, match="事件包"):
        adapt_edge_packet(root, **options)


def test_explicit_crop_selection_does_not_depend_on_frame_order(packet):
    root, options = packet
    path = root / "metadata.json"
    metadata = json.loads(path.read_text(encoding="utf-8"))
    metadata["frames"].reverse()
    path.write_text(json.dumps(metadata), encoding="utf-8")
    assert adapt_edge_packet(root, **options).vision_input.request.images[0].frame_id == "crop"


def test_truncated_png_is_rejected_even_when_header_and_digest_match(packet):
    root, options = packet
    path = root / "crop.png"
    header = path.read_bytes()[:24]
    path.write_bytes(header)
    metadata_path = root / "metadata.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    metadata["frames"][0].update(byte_size=len(header), sha256=hashlib.sha256(header).hexdigest())
    metadata_path.write_text(json.dumps(metadata), encoding="utf-8")
    with pytest.raises(AgentFailure):
        adapt_edge_packet(root, **options)
