"""从 edge 发布器生成真实单图包，再校验①适配。"""

import hashlib
import json
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from fridge_agents.errors import AgentFailure
from fridge_agents.vision.edge_adapter import adapt_edge_packet
from fridge_agents.vision.graph import build_vision_agent
from test_vision import StubProvider, food_json


@pytest.fixture
def packet(workspace, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "apps/backend/edge"))
    from edge.config import PublishConfig
    from edge.contract import EventMaterial, validate_packet
    from edge.publish import Publisher
    from edge.types import Frame

    origin = Image.new("RGB", (24, 20), "green")
    original_bytes, crop_bytes = BytesIO(), BytesIO()
    origin.save(original_bytes, format="PNG")
    coordinates = (6, 5, 18, 15)
    origin.crop(coordinates).save(crop_bytes, format="PNG")
    now = datetime(2026, 11, 15, tzinfo=UTC)
    material = EventMaterial(event_id="edge_event", occurred_at=now, direction="in",
        direction_state="confirmed", zones=("outside", "gate", "inside"), motion_observed=True,
        detector_version="stub", tracker_version="stub", crop_frame_id="crop", crop_captured_at=now,
        crop_width=12, crop_height=10, crop=crop_bytes.getvalue(),
        source_frame=Frame("origin", now, 24, 20, original_bytes.getvalue(), "image/png"),
        crop_xyxy=coordinates, media_type="image/png")
    publisher = Publisher(PublishConfig(data_dir=str(workspace.root / "packet")))
    publisher.ensure_layout()
    root = publisher.publish(material).path
    options = dict(workspace=workspace, binding=dict(request_id="request", task_id="task", event_id="edge_event",
        observed_event_version=3, inference_run_id="run"), crop_frame_id="crop",
        media_refs={"crop": "private_crop"}, validate_packet=validate_packet)
    return root, options


def test_edge_crop_runs_single_frame_graph_without_changing_packet(packet):
    root, options = packet
    before = {path.name: path.read_bytes() for path in root.iterdir()}
    value = adapt_edge_packet(root, **options)
    assert len(value.vision_input.request.images) == 1
    assert value.vision_input.request.images[0].frame_id == "crop"
    assert value.sidecar["source"]["source_frame_id"] == "origin"
    assert value.sidecar["source"]["crop_xyxy"] == [6, 5, 18, 15]
    assert set(before) == {"crop.png", "metadata.json", "source.json"}
    provider = StubProvider(food_json())
    result = build_vision_agent(provider, options["workspace"]).invoke({"input": value.vision_input})["result"]
    assert result.error is None and provider.calls == 1
    assert result.response.observed_event_version == 3
    assert result.response.items[0].evidence_frame_ids == ["crop"]
    assert not value.sidecar["backend_acceptance_verified"]
    assert {path.name: path.read_bytes() for path in root.iterdir()} == before


@pytest.mark.parametrize("fault", ["binding", "version", "event", "media", "crop", "missing", "digest", "extra_image", "origin_digest", "candidate", "escape", "frame_escape", "outside", "source"])
def test_edge_adapter_rejects_bad_packages_before_model(packet, fault):
    root, options = packet
    if fault == "binding":
        del options["binding"]["task_id"]
    elif fault == "version":
        options["binding"]["observed_event_version"] = True
    elif fault == "event":
        options["binding"]["event_id"] = "another"
    elif fault == "media":
        del options["media_refs"]["crop"]
    elif fault == "crop":
        options["crop_frame_id"] = "origin"
    elif fault == "missing":
        (root / "crop.png").unlink()
    elif fault == "digest":
        (root / "crop.png").write_bytes(b"changed")
    elif fault == "extra_image":
        (root / "origin.png").write_bytes((root / "crop.png").read_bytes())
    elif fault == "origin_digest":
        path = root / "source.json"
        source = json.loads(path.read_text(encoding="utf-8"))
        source["source_sha256"] = "invalid"
        path.write_text(json.dumps(source), encoding="utf-8")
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


def test_second_declared_image_is_rejected(packet):
    root, options = packet
    path = root / "metadata.json"
    metadata = json.loads(path.read_text(encoding="utf-8"))
    metadata["frames"].append({**metadata["frames"][0], "frame_id": "origin"})
    path.write_text(json.dumps(metadata), encoding="utf-8")
    with pytest.raises(AgentFailure, match="一张裁剪图"):
        adapt_edge_packet(root, **options)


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
