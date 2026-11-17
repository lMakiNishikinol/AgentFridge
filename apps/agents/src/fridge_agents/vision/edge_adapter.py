"""只读 edge 事件包到①单帧输入；不承担受理、鉴权或库存动作。"""

import json
from collections.abc import Callable, Mapping
from io import BytesIO
from pathlib import Path

from PIL import Image
from fridge_bridge.vision import VisionRequest

from fridge_agents.config import Workspace
from fridge_agents.errors import AgentFailure
from fridge_agents.vision.schemas import StrictModel, VisionInput


class AdaptedEdgeFrame(StrictModel):
    vision_input: VisionInput
    sidecar: dict


def adapt_edge_packet(packet_dir: Path, *, workspace: Workspace, binding: Mapping,
                      crop_frame_id: str, media_refs: Mapping[str, str],
                      validate_packet: Callable) -> AdaptedEdgeFrame:
    """validate_packet 必须注入 edge.contract.validate_packet，不复制其算法。

    binding 必须显式含 request_id/task_id/event_id/observed_event_version/
    inference_run_id。media_refs 只包含裁剪图的 frame_id 到私有 media_ref 的映射。
    合法输入返回单帧 VisionInput 和独立旁路快照；失败抛 EDGE_ADAPTER_REJECTED。
    """
    try:
        root = workspace.inside(packet_dir)
        if not root.is_dir() or (root / "candidate.json").exists():
            raise ValueError("仅接受事件包，不将运动候选转换为已确认事件")
        required = {"request_id", "task_id", "event_id", "observed_event_version", "inference_run_id"}
        if set(binding) != required or not callable(validate_packet):
            raise ValueError("缺少显式绑定或 edge 校验器")

        def read_local(name, limit):
            path = workspace.inside(root / name)
            if not path.is_relative_to(root):
                raise AgentFailure("EDGE_PATH_REJECTED", "事件包文件路径逃逸")
            if not path.is_file():
                raise AgentFailure("EDGE_FILE_MISSING", "事件包缺少必要元数据、来源或图片文件")
            with path.open("rb") as stream:
                content = stream.read(limit + 1)
            if len(content) > limit:
                raise ValueError("包内文件超过局部读取上限")
            return path, content

        _, metadata_bytes = read_local("metadata.json", 1024 * 1024)
        _, source_bytes = read_local("source.json", 1024 * 1024)
        metadata = json.loads(metadata_bytes)
        source = json.loads(source_bytes)
        if (metadata["event_id"] != binding["event_id"] or source["event_id"] != binding["event_id"]
                or source["crop_frame_id"] != crop_frame_id
                or source["direction"] != metadata["direction"] or source["zones"] != metadata["evidence"]["zones"]):
            raise AgentFailure("EDGE_BINDING_MISMATCH", "事件包绑定、选帧或来源关联不一致")
        frames = metadata["frames"]
        if len(frames) != 1 or frames[0]["frame_id"] != crop_frame_id or set(media_refs) != {crop_frame_id}:
            raise AgentFailure("EDGE_MEDIA_MAPPING_INVALID", "事件包必须只声明并映射一张裁剪图")
        frame = frames[0]
        request = VisionRequest.model_validate({**binding, "images": [{"frame_id": crop_frame_id,
            "media_ref": media_refs[crop_frame_id], "sha256": frame["sha256"]}]})
        extension = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}[frame["media_type"]]
        filename = crop_frame_id + extension
        path, data = read_local(filename, 5 * 1024 * 1024)
        images = {entry.name for entry in root.iterdir()
                  if entry.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}}
        if images != {filename}:
            raise AgentFailure("EDGE_MEDIA_MAPPING_INVALID", "事件包目录必须只包含声明的裁剪图")
        try:
            mode = validate_packet(metadata, [(crop_frame_id, data, frame["media_type"])], source=source)
        except Exception as exc:
            raise AgentFailure("EDGE_PACKET_INTEGRITY_FAILED", "事件包元数据、图片或来源校验失败") from exc
        # edge 嗅探器只检查头；额外确保完整图片可解码（不复制 edge 校验规则）。
        with Image.open(BytesIO(data)) as image:
            image.load()
        return AdaptedEdgeFrame(vision_input=VisionInput(request=request,
            local_images={media_refs[crop_frame_id]: path}), sidecar={
                "metadata": metadata, "source": source, "binding": request.model_dump(mode="json"),
                "media_refs": dict(media_refs), "local_paths": {crop_frame_id: str(path)},
                "selected_crop_frame_id": crop_frame_id, "edge_validation_mode": mode,
                "backend_acceptance_verified": False, "inventory_applied": False})
    except AgentFailure:
        raise
    except Exception as exc:
        raise AgentFailure("EDGE_ADAPTER_REJECTED", "事件包、显式绑定、媒体映射或图片校验失败") from exc
