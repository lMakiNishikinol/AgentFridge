"""只读 edge 事件包到①单帧输入；不承担受理、鉴权或库存动作。"""

import json
from collections.abc import Callable, Mapping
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
    inference_run_id。media_refs 为本包全部 frame_id 到私有 media_ref 的映射。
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
        ids = [frame["frame_id"] for frame in frames]
        if (len(ids) != len(set(ids)) or set(media_refs) != set(ids)
                or crop_frame_id not in ids or len(set(media_refs.values())) != len(ids)):
            raise AgentFailure("EDGE_MEDIA_MAPPING_INVALID", "事件包帧选择或媒体映射不完整")
        origin = source.get("origin_frame_id")
        if origin is not None and (origin not in ids or origin == crop_frame_id):
            raise ValueError("原帧来源不一致")
        files, paths = [], {}
        for frame in frames:
            # 文件定位规则来自 edge 包布局；字节／契约校验完全委托 edge。
            extension = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}[frame["media_type"]]
            frame_id = frame["frame_id"]
            if Path(frame_id).name != frame_id or "/" in frame_id or "\\" in frame_id:
                raise ValueError("frame_id 不能作为任意路径")
            path, data = read_local(frame_id + extension, 20 * 1024 * 1024)
            files.append((frame_id, data, frame["media_type"]))
            paths[frame_id] = path
            # 包中所有媒体引用也按现有公共图片字段验证，不自行发明 ID。
            VisionRequest.model_validate({**binding, "images": [{"frame_id": frame_id,
                "media_ref": media_refs[frame_id], "sha256": frame["sha256"]}]})
        try:
            mode = validate_packet(metadata, files)
        except Exception as exc:
            raise AgentFailure("EDGE_PACKET_INTEGRITY_FAILED", "事件包元数据或图片SHA256、尺寸、类型、大小校验失败") from exc
        # edge 嗅探器只检查头；额外确保完整图片可解码（不复制 edge 校验规则）。
        from io import BytesIO
        for _, data, _ in files:
            with Image.open(BytesIO(data)) as image:
                image.load()
        frame = next(frame for frame in frames if frame["frame_id"] == crop_frame_id)
        request = VisionRequest.model_validate({**binding, "images": [{"frame_id": crop_frame_id,
            "media_ref": media_refs[crop_frame_id], "sha256": frame["sha256"]}]})
        return AdaptedEdgeFrame(vision_input=VisionInput(request=request,
            local_images={media_refs[crop_frame_id]: paths[crop_frame_id]}), sidecar={
                "metadata": metadata, "source": source, "binding": request.model_dump(mode="json"),
                "media_refs": dict(media_refs), "local_paths": {key: str(path) for key, path in paths.items()},
                "selected_crop_frame_id": crop_frame_id, "edge_validation_mode": mode,
                "backend_acceptance_verified": False, "inventory_applied": False})
    except AgentFailure:
        raise
    except Exception as exc:
        raise AgentFailure("EDGE_ADAPTER_REJECTED", "事件包、显式绑定、媒体映射或图片校验失败") from exc
