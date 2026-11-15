"""Contract projection and byte-level verification.

Projection: ``frames[0]`` is the crop (the R01 main image), ``frames[1]`` is the
original frame carrying normalized detections. Both are legal within the 1-3
frame limit and keep the contract sentence "boxes are normalized xyxy against
the original frame" meaningful. A crop-only packet stays supported because the
DTO allows it.

Verification never trusts declared values: sizes, digests, real media type and
pixel dimensions are recomputed from the bytes with a small header sniffer, so
this runs on a phone without Pillow. When the shared contract package is
importable the packet is additionally validated by the authoritative pydantic
DTO; on a device where pydantic is unavailable the local validator enforces the
same documented constraints and the packet records which mode ran.
"""

from __future__ import annotations

import copy
import hashlib
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

CONTRACT_VERSION = "vision-reservation-0.1"
ID_PATTERN = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
DIGEST_PATTERN = re.compile(r"^[0-9a-f]{64}$")
MAX_FRAME_BYTES = 5 * 1024 * 1024
MAX_SIDE = 16384
MAX_FRAMES = 3
MEDIA_TYPES: tuple[str, ...] = ("image/jpeg", "image/png", "image/webp")
EXTENSIONS = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
ZONES: tuple[str, ...] = ("outside", "gate", "inside")

_TOP_KEYS = {"contract_version", "event_id", "occurred_at", "direction", "direction_state", "evidence", "frames"}
_EVIDENCE_KEYS = {"motion_observed", "zones", "detector_version", "tracker_version"}
_FRAME_KEYS = {"frame_id", "captured_at", "width", "height", "media_type", "byte_size", "sha256", "detections"}
_DETECTION_KEYS = {"box", "class_id", "detector_label", "confidence", "track_id"}
_BOX_KEYS = {"x1", "y1", "x2", "y2"}


class ContractViolation(ValueError):
    """Raised when a packet would not be accepted by the reserved receiver."""


try:  # pragma: no cover - import success depends on the install
    from fridge_bridge.edge import EdgeEventMetadata as _SharedMetadata
except Exception:  # noqa: BLE001 - any import failure means "not available"
    _SharedMetadata = None


def strict_available() -> bool:
    return _SharedMetadata is not None


def sha256_hex(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


# --------------------------------------------------------------------------
# image header sniffing (no Pillow, no opencv)
# --------------------------------------------------------------------------
_SOF_MARKERS = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}


def _sniff_jpeg(data: bytes) -> tuple[int, int] | None:
    if len(data) < 4 or data[0] != 0xFF or data[1] != 0xD8:
        return None
    pos = 2
    size = len(data)
    while pos + 4 <= size:
        if data[pos] != 0xFF:
            pos += 1
            continue
        marker = data[pos + 1]
        if marker == 0xFF:
            pos += 1
            continue
        if marker in (0xD8, 0xD9, 0x01) or 0xD0 <= marker <= 0xD7:
            pos += 2
            continue
        segment = int.from_bytes(data[pos + 2 : pos + 4], "big")
        if segment < 2 or pos + 2 + segment > size:
            return None
        if marker in _SOF_MARKERS:
            if pos + 9 > size:
                return None
            height = int.from_bytes(data[pos + 5 : pos + 7], "big")
            width = int.from_bytes(data[pos + 7 : pos + 9], "big")
            if width <= 0 or height <= 0:
                return None
            return width, height
        pos += 2 + segment
        if segment == 0:
            return None
    return None


def _sniff_png(data: bytes) -> tuple[int, int] | None:
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        return None
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    if width <= 0 or height <= 0:
        return None
    return width, height


def _sniff_webp(data: bytes) -> tuple[int, int] | None:
    if len(data) < 20 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return None
    chunk = data[12:16]
    payload = data[20:]
    if chunk == b"VP8X":
        if len(payload) < 10:
            return None
        width = 1 + int.from_bytes(payload[4:7], "little")
        height = 1 + int.from_bytes(payload[7:10], "little")
        return width, height
    if chunk == b"VP8 ":
        if len(payload) < 10 or payload[3:6] != b"\x9d\x01\x2a":
            return None
        width = int.from_bytes(payload[6:8], "little") & 0x3FFF
        height = int.from_bytes(payload[8:10], "little") & 0x3FFF
        return (width, height) if width and height else None
    if chunk == b"VP8L":
        if len(payload) < 5 or payload[0] != 0x2F:
            return None
        bits = int.from_bytes(payload[1:5], "little")
        width = (bits & 0x3FFF) + 1
        height = ((bits >> 14) & 0x3FFF) + 1
        return width, height
    return None


def sniff_image(data: bytes) -> tuple[str, int, int]:
    """Return ``(media_type, width, height)`` from the bytes themselves."""
    for media_type, sniff in (
        ("image/jpeg", _sniff_jpeg),
        ("image/png", _sniff_png),
        ("image/webp", _sniff_webp),
    ):
        size = sniff(data)
        if size is not None:
            width, height = size
            return media_type, width, height
    raise ContractViolation("FRAME_CONTENT_INVALID: 无法识别的图片字节")


# --------------------------------------------------------------------------
# projection
# --------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class EventMaterial:
    """Everything needed to publish one event packet, in original frames."""

    event_id: str
    occurred_at: datetime
    direction: str
    direction_state: str
    zones: tuple[str, ...]
    motion_observed: bool
    detector_version: str | None
    tracker_version: str | None
    crop_frame_id: str
    crop_captured_at: datetime
    crop_width: int
    crop_height: int
    crop: bytes
    origin_frame_id: str | None = None
    origin_captured_at: datetime | None = None
    origin_width: int | None = None
    origin_height: int | None = None
    origin: bytes | None = None
    detections: tuple[dict[str, Any], ...] = ()
    media_type: str = "image/jpeg"

    def frame_files(self) -> list[tuple[str, bytes, str]]:
        files = [(self.crop_frame_id, self.crop, self.media_type)]
        if self.origin is not None and self.origin_frame_id is not None:
            files.append((self.origin_frame_id, self.origin, self.media_type))
        return files


def _iso(value: datetime, where: str) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ContractViolation(f"{where} 必须是带时区的时间")
    return value.isoformat()


def build_metadata(material: EventMaterial) -> dict[str, Any]:
    if material.media_type not in MEDIA_TYPES:
        raise ContractViolation("media_type 不受支持")
    if not ID_PATTERN.match(material.event_id):
        raise ContractViolation("event_id 不符合 ID 约束")

    crop = {
        "frame_id": material.crop_frame_id,
        "captured_at": _iso(material.crop_captured_at, "crop.captured_at"),
        "width": int(material.crop_width),
        "height": int(material.crop_height),
        "media_type": material.media_type,
        "byte_size": len(material.crop),
        "sha256": sha256_hex(material.crop),
        "detections": [],
    }
    frames = [crop]
    if material.origin is not None and material.origin_frame_id is not None:
        if material.origin_captured_at is None:
            raise ContractViolation("origin 帧缺少 captured_at")
        frames.append(
            {
                "frame_id": material.origin_frame_id,
                "captured_at": _iso(material.origin_captured_at, "origin.captured_at"),
                "width": int(material.origin_width or 0),
                "height": int(material.origin_height or 0),
                "media_type": material.media_type,
                "byte_size": len(material.origin),
                "sha256": sha256_hex(material.origin),
                "detections": [copy.deepcopy(item) for item in material.detections],
            }
        )

    return {
        "contract_version": CONTRACT_VERSION,
        "event_id": material.event_id,
        "occurred_at": _iso(material.occurred_at, "occurred_at"),
        "direction": material.direction,
        "direction_state": material.direction_state,
        "evidence": {
            "motion_observed": bool(material.motion_observed),
            "zones": list(material.zones),
            "detector_version": material.detector_version,
            "tracker_version": material.tracker_version,
        },
        "frames": frames,
    }


# --------------------------------------------------------------------------
# validation
# --------------------------------------------------------------------------
def _check_keys(payload: dict[str, Any], allowed: set[str], where: str) -> None:
    extra = set(payload) - allowed
    if extra:
        raise ContractViolation(f"{where} 含未知字段: {sorted(extra)}")


def _check_id(value: Any, where: str) -> None:
    if not isinstance(value, str) or not ID_PATTERN.match(value):
        raise ContractViolation(f"{where} 不符合 ID 约束")


def _check_time(value: Any, where: str) -> None:
    if not isinstance(value, str):
        raise ContractViolation(f"{where} 必须是 ISO 时间字符串")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ContractViolation(f"{where} 不是合法 ISO 时间") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ContractViolation(f"{where} 必须带时区")


def _check_finite(value: Any, where: str, *, low: float, high: float) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ContractViolation(f"{where} 必须是数字")
    number = float(value)
    if number != number or number in (float("inf"), float("-inf")):
        raise ContractViolation(f"{where} 必须是有限数字")
    if not low <= number <= high:
        raise ContractViolation(f"{where} 需在 [{low}, {high}]")


def validate_local(metadata: dict[str, Any]) -> None:
    """Enforce the documented DTO constraints without pydantic."""
    if not isinstance(metadata, dict):
        raise ContractViolation("metadata 必须是对象")
    _check_keys(metadata, _TOP_KEYS, "metadata")
    if metadata.get("contract_version") != CONTRACT_VERSION:
        raise ContractViolation(f"contract_version 必须是 {CONTRACT_VERSION}")
    _check_id(metadata.get("event_id"), "event_id")
    _check_time(metadata.get("occurred_at"), "occurred_at")

    direction = metadata.get("direction")
    direction_state = metadata.get("direction_state")
    if direction not in ("in", "out", "ambiguous"):
        raise ContractViolation("direction 取值非法")
    if direction_state not in ("confirmed", "ambiguous"):
        raise ContractViolation("direction_state 取值非法")
    if (direction == "ambiguous") != (direction_state == "ambiguous"):
        raise ContractViolation("direction 与 direction_state 的歧义状态必须一致")

    evidence = metadata.get("evidence")
    if not isinstance(evidence, dict):
        raise ContractViolation("evidence 必须是对象")
    _check_keys(evidence, _EVIDENCE_KEYS, "evidence")
    if not isinstance(evidence.get("motion_observed"), bool):
        raise ContractViolation("evidence.motion_observed 必须是布尔值")
    zones = evidence.get("zones", [])
    if not isinstance(zones, list) or len(zones) > 64:
        raise ContractViolation("evidence.zones 必须是长度不超过 64 的数组")
    if any(zone not in ZONES for zone in zones):
        raise ContractViolation("evidence.zones 含非法区域")
    for key in ("detector_version", "tracker_version"):
        value = evidence.get(key)
        if value is not None and (not isinstance(value, str) or len(value) > 100):
            raise ContractViolation(f"evidence.{key} 必须是长度不超过 100 的字符串或 null")

    frames = metadata.get("frames")
    if not isinstance(frames, list) or not 1 <= len(frames) <= MAX_FRAMES:
        raise ContractViolation(f"frames 必须有 1—{MAX_FRAMES} 帧")
    seen: set[str] = set()
    for frame in frames:
        if not isinstance(frame, dict):
            raise ContractViolation("frame 必须是对象")
        _check_keys(frame, _FRAME_KEYS, "frame")
        frame_id = frame.get("frame_id")
        _check_id(frame_id, "frames[].frame_id")
        if frame_id in seen:
            raise ContractViolation("frames[].frame_id 必须唯一")
        seen.add(frame_id)
        _check_time(frame.get("captured_at"), "frames[].captured_at")
        for key in ("width", "height"):
            value = frame.get(key)
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_SIDE:
                raise ContractViolation(f"frames[].{key} 需在 1—{MAX_SIDE}")
        if frame.get("media_type") not in MEDIA_TYPES:
            raise ContractViolation("frames[].media_type 取值非法")
        byte_size = frame.get("byte_size")
        if (
            isinstance(byte_size, bool)
            or not isinstance(byte_size, int)
            or not 1 <= byte_size <= MAX_FRAME_BYTES
        ):
            raise ContractViolation("frames[].byte_size 需在 1 字节—5 MiB")
        digest = frame.get("sha256")
        if not isinstance(digest, str) or not DIGEST_PATTERN.match(digest):
            raise ContractViolation("frames[].sha256 必须是 64 位小写 hex")

        detections = frame.get("detections", [])
        if not isinstance(detections, list) or len(detections) > 100:
            raise ContractViolation("frames[].detections 必须是长度不超过 100 的数组")
        for detection in detections:
            if not isinstance(detection, dict):
                raise ContractViolation("detection 必须是对象")
            _check_keys(detection, _DETECTION_KEYS, "detection")
            box = detection.get("box")
            if not isinstance(box, dict):
                raise ContractViolation("detection.box 必须是对象")
            _check_keys(box, _BOX_KEYS, "detection.box")
            for key in _BOX_KEYS:
                _check_finite(box.get(key), f"detection.box.{key}", low=0.0, high=1.0)
            if not float(box["x1"]) < float(box["x2"]) or not float(box["y1"]) < float(box["y2"]):
                raise ContractViolation("detection.box 必须有正宽高")
            class_id = detection.get("class_id")
            if class_id is not None and (
                isinstance(class_id, bool) or not isinstance(class_id, int) or class_id < 0
            ):
                raise ContractViolation("detection.class_id 必须是非负整数或 null")
            label = detection.get("detector_label")
            if label is not None and (not isinstance(label, str) or len(label) > 100):
                raise ContractViolation("detection.detector_label 必须是长度不超过 100 的字符串")
            confidence = detection.get("confidence")
            if confidence is not None:
                _check_finite(confidence, "detection.confidence", low=0.0, high=1.0)
            track_id = detection.get("track_id")
            if track_id is not None:
                _check_id(track_id, "detection.track_id")


def validate_metadata(metadata: dict[str, Any]) -> str:
    """Validate against the shared DTO when available, else locally.

    Returns the mode that ran (``"strict"`` or ``"local"``).
    """
    if _SharedMetadata is not None:
        try:
            _SharedMetadata.model_validate(metadata)
        except Exception as exc:  # pydantic ValidationError, kept dependency-free
            raise ContractViolation(f"契约校验失败: {exc}") from exc
        return "strict"
    validate_local(metadata)
    return "local"


def validate_files(
    metadata: dict[str, Any],
    files: list[tuple[str, bytes, str]],
) -> None:
    """Recompute size, digest, media type and dimensions from the actual bytes."""
    frames = metadata.get("frames", [])
    expected = {frame["frame_id"]: frame for frame in frames}
    indexed: dict[str, tuple[bytes, str]] = {}
    for frame_id, payload, media_type in files:
        if frame_id in indexed:
            raise ContractViolation(f"重复的 frame 文件: {frame_id}")
        indexed[frame_id] = (payload, media_type)
    if set(indexed) != set(expected):
        raise ContractViolation("FRAME_SET_MISMATCH: 文件集合与 frames 不一致")

    for frame_id, (payload, declared) in indexed.items():
        frame = expected[frame_id]
        if len(payload) != frame["byte_size"]:
            raise ContractViolation(f"{frame_id}: byte_size 与实际字节不符")
        if sha256_hex(payload) != frame["sha256"]:
            raise ContractViolation(f"{frame_id}: sha256 与实际字节不符")
        actual_type, width, height = sniff_image(payload)
        if declared != actual_type or frame["media_type"] != actual_type:
            raise ContractViolation(f"{frame_id}: 声明的 media_type 与实际不符")
        if (width, height) != (frame["width"], frame["height"]):
            raise ContractViolation(
                f"{frame_id}: 声明尺寸 {frame['width']}x{frame['height']} 与实际 {width}x{height} 不符"
            )


def validate_packet(metadata: dict[str, Any], files: list[tuple[str, bytes, str]]) -> str:
    mode = validate_metadata(metadata)
    validate_files(metadata, files)
    return mode
