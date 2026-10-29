from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from app.core.errors import AppError
from app.devices.contracts import DeviceBinding, EdgeEventMetadata, EventAccepted


@dataclass(frozen=True)
class FrameUpload:
    frame_id: str
    content: bytes
    media_type: str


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
