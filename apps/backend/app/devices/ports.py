from collections.abc import Sequence
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from typing import Protocol

from PIL import Image, UnidentifiedImageError

from app.core.errors import AppError
from app.devices.contracts import DeviceBinding, EdgeEventMetadata, EventAccepted, FrameManifest


@dataclass(frozen=True)
class FrameUpload:
    frame_id: str
    content: bytes
    media_type: str


def validate_frame_uploads(frames: Sequence[FrameManifest], files: Sequence[FrameUpload]):
    """Check bytes before any durable ACK; never trust filenames or declared MIME alone."""
    indexed = {upload.frame_id: upload for upload in files}
    if len(indexed) != len(files) or set(indexed) != {f.frame_id for f in frames}:
        raise ValueError("FRAME_SET_MISMATCH")
    formats = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}
    for frame in frames:
        upload = indexed[frame.frame_id]
        if (
            len(upload.content) != frame.byte_size
            or upload.media_type != frame.media_type
            or sha256(upload.content).hexdigest() != frame.sha256
        ):
            raise ValueError("FRAME_INTEGRITY_INVALID")
        try:
            with Image.open(BytesIO(upload.content)) as image:
                if (
                    image.size != (frame.width, frame.height)
                    or formats.get(image.format) != frame.media_type
                ):
                    raise ValueError("FRAME_CONTENT_INVALID")
                image.verify()
        except (
            UnidentifiedImageError,
            OSError,
            Image.DecompressionBombError,
            Image.DecompressionBombWarning,
        ) as exc:
            raise ValueError("FRAME_CONTENT_INVALID") from exc


class EdgeEventReceiver(Protocol):
    def receive(
        self,
        *,
        binding: DeviceBinding,
        metadata: EdgeEventMetadata,
        files: Sequence[FrameUpload],
        idempotency_key: str,
        observed_event_version: int = 0,
        request_id: str = "",
        source: dict | None = None,
    ) -> EventAccepted:
        """Atomically persist event, frame reference, media record and job; ACK after commit.

        真实实现在 ``app.integration.edge_events.PostgresEdgeEventReceiver``，由
        ``create_app`` 装配到 ``app.state.edge_events``。
        """
        ...


class DisabledEdgeEventReceiver:
    """未接线环境的显式占位；应用装配不使用它，只用于断言“未接线即失败”。"""

    def receive(
        self,
        *,
        binding: DeviceBinding,
        metadata: EdgeEventMetadata,
        files: Sequence[FrameUpload],
        idempotency_key: str,
        observed_event_version: int = 0,
        request_id: str = "",
        source: dict | None = None,
    ) -> EventAccepted:
        raise AppError(503, "UPSTREAM_UNAVAILABLE", "设备事件接收未接线，拒绝假装已受理")
