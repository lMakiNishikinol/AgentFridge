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
    ) -> EventAccepted:
        """Future atomic event/media-reference/job persistence; ACK only after commit."""
        ...


class DisabledEdgeEventReceiver:
    def receive(
        self,
        *,
        binding: DeviceBinding,
        metadata: EdgeEventMetadata,
        files: Sequence[FrameUpload],
        idempotency_key: str,
    ) -> EventAccepted:
        raise AppError(503, "UPSTREAM_UNAVAILABLE", "设备事件接收仅预留接口，尚未启用")
