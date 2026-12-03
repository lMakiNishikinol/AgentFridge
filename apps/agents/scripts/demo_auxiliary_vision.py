"""用仓库内合成样例验证主图、辅助图和单图回退。"""

import argparse
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import sys

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[3]
SAMPLE = ROOT / "apps/agents/examples/auxiliary_vision"
sys.path[:0] = [
    str(ROOT / "apps/agents/src"), str(ROOT / "packages/bridge-contracts/src"),
    str(ROOT / "apps/backend/edge"),
]
os.environ.update(LANGSMITH_TRACING="false", LANGCHAIN_TRACING_V2="false")

from edge.contract import validate_packet
from PIL import Image

from fridge_agents.config import Workspace
from fridge_agents.errors import AgentFailure
from fridge_agents.vision.edge_adapter import adapt_edge_packet
from fridge_agents.vision.graph import build_vision_agent
from fridge_agents.vision.mapping import map_observation
from fridge_agents.vision.normalization import normalize_food
from fridge_agents.vision.providers import ProviderReply
from fridge_agents.vision.schemas import FoodBatch


@dataclass(frozen=True)
class FrameEvidence:
    event_id: str
    track_id: str
    object_id: str
    frame_id: str
    frame_number: int
    path: str
    sha256: str


def check_auxiliary(workspace, primary, proposed, approved, gap):
    if proposed.event_id != primary.event_id:
        return "event_mismatch"
    if proposed.track_id != primary.track_id:
        return "track_mismatch"
    if proposed.object_id != primary.object_id:
        return "conflicting_identity"
    if proposed.frame_id == gap["proposal"]["frame_id"] and gap["missing_observations"]:
        return "association_gap"
    if (proposed.frame_id, proposed.frame_number) != (approved.frame_id, approved.frame_number):
        return "identity_or_continuity_unverified"
    try:
        path = workspace.inside(proposed.path)
    except ValueError:
        return "auxiliary_path_rejected"
    if not path.is_file():
        return "auxiliary_missing"
    if proposed.sha256 != approved.sha256:
        return "auxiliary_digest_mismatch"
    try:
        with path.open("rb") as stream:
            data = stream.read(5 * 1024 * 1024 + 1)
        if len(data) > 5 * 1024 * 1024:
            return "auxiliary_too_large"
        if sha256(data).hexdigest() != proposed.sha256:
            return "auxiliary_digest_mismatch"
        with Image.open(BytesIO(data)) as image:
            image.load()
    except (OSError, Image.DecompressionBombError):
        return "auxiliary_unreadable"
    return None


class FixedProvider:
    mode = "test"

    def __init__(self, workspace, primary, fixture, case):
        self.workspace = workspace
        self.primary = primary
        self.fixture = fixture
        self.case = case
        self.calls = []

    def describe(self, image, _prompt):
        if image != self.workspace.inside(self.primary.path):
            raise ValueError("单图入口实际读取的图片与主图不一致")
        return self.respond([self.primary])

    def respond(self, images):
        received = [image.frame_id for image in images]
        cited = self.fixture["evidence_frame_ids"]
        if not cited or len(cited) != len(set(cited)) or set(cited) - set(received):
            raise ValueError("固定响应只能引用本次已接收的帧")
        for image in images:
            with self.workspace.inside(image.path).open("rb") as stream:
                if sha256(stream.read(5 * 1024 * 1024 + 1)).hexdigest() != image.sha256:
                    raise ValueError("固定响应调用前图片摘要发生变化")
        batch = self.fixture["batch"]
        self.calls.append({"received_frame_ids": received, "evidence_frame_ids": cited, "raw_batch": batch})
        return ProviderReply(json.dumps(batch, ensure_ascii=False), "synthetic-fixed-response",
                             f"fixture-{self.case}", datetime(2026, 1, 1, tzinfo=UTC))


def run_case(workspace, adapted, primary, proposed, approved, gap, fixtures, case):
    reason = check_auxiliary(workspace, primary, proposed, approved, gap) if proposed else None
    images = [primary, proposed] if proposed and reason is None else [primary]
    pair = len(images) == 2
    provider = FixedProvider(workspace, primary, fixtures["pair" if pair else "single"], case)
    value = adapted.vision_input
    if pair:
        reply = provider.respond(images)
        batch = FoodBatch.model_validate_json(reply.content)
        foods = [normalize_food(food) for food in batch.foods]
        # 复用数量和缺口规则。双图证据由演示单独记录，单图映射结果不向外输出。
        observation, _ = map_observation(value, foods, reply, provider.mode)
        r01 = None
    else:
        result = build_vision_agent(provider, workspace).invoke({"input": value})["result"]
        if result.error:
            raise AgentFailure(result.error.code, result.error.message)
        observation, foods = result.response, result.foods
        r01 = observation.model_dump(mode="json")

    call, = provider.calls
    food, = foods
    item, = observation.items
    return {
        "input": {"event_binding": value.request.model_dump(mode="json", exclude={"images"}),
                  "auxiliary_proposal": asdict(proposed) if proposed else None,
                  "images": [asdict(image) for image in images]},
        "output": {"response_source": "fixed_fixture", "real_model_called": False,
                   "backend_acceptance_verified": False, "inventory_applied": False,
                   "auxiliary_rejection": reason, "fixed_call": call, "state": observation.state,
                   "foods": [{"observation": food.model_dump(mode="json"), "quantity": item.quantity,
                              "unit": item.unit, "information_gaps": item.information_gaps,
                              "evidence_frame_ids": call["evidence_frame_ids"]}],
                   "r01_test_output": r01},
    }


def build_report(sample_dir):
    workspace = Workspace(sample_dir)
    sample = json.loads(workspace.inside("sample.json").read_text(encoding="utf-8"))
    if sample["fixture_origin"] != "synthetic":
        raise ValueError("演示需要合成样例")
    primary = FrameEvidence(**sample["primary"])
    approved = FrameEvidence(**sample["approved_auxiliary"])
    swap = FrameEvidence(**sample["same_track_swap"])
    gap = sample["observation_gap"]
    binding = sample["event_binding"]
    adapted = adapt_edge_packet(
        workspace.inside(sample["packet_dir"]), workspace=workspace, binding=binding,
        crop_frame_id=primary.frame_id, media_refs={primary.frame_id: "demo-primary"},
        validate_packet=validate_packet,
    )
    request = adapted.vision_input.request
    source = adapted.sidecar["source"]
    if (primary.event_id != request.event_id or primary.sha256 != request.images[0].sha256
            or workspace.inside(primary.path) != adapted.vision_input.local_images["demo-primary"]
            or primary.track_id != source["extras"]["primary_track_id"]
            or primary.frame_number != source["extras"]["demo_frame_number"]):
        raise ValueError("样例主图与已校验事件包不一致")
    proposals = {
        "primary_only": None,
        "primary_with_auxiliary": approved,
        "auxiliary_missing": replace(approved, path="missing.png"),
        "auxiliary_digest_mismatch": replace(approved, sha256="0" * 64),
        "event_mismatch": replace(approved, event_id="demo-other-event"),
        "conflicting_identity": swap,
        "association_gap": FrameEvidence(**gap["proposal"]),
    }
    cases = {name: run_case(workspace, adapted, primary, proposed, approved, gap,
                            sample["fixed_responses"], name) for name, proposed in proposals.items()}
    expected = {"primary_only": None, "primary_with_auxiliary": None}
    mismatches = [name for name, case in cases.items()
                  if case["output"]["auxiliary_rejection"] != expected.get(name, name)]
    return {"fixture_origin": "synthetic", "unexpected_cases": mismatches, "cases": cases}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample-dir", type=Path, default=SAMPLE, help="含 sample.json 的合成样例目录")
    parser.add_argument("--output", type=Path, help="新建输出文件；省略时打印到标准输出")
    args = parser.parse_args(argv)
    try:
        report = build_report(args.sample_dir)
        payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        if args.output:
            with args.output.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(payload)
        else:
            sys.stdout.write(payload)
    except AgentFailure as exc:
        print(f"{exc.detail.code} {exc.detail.message}", file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"离线演示失败。{exc}", file=sys.stderr)
        return 1
    return int(bool(report["unexpected_cases"]))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
