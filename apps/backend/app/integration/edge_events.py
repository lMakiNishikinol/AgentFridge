"""W04 设备事件接收端真实实现：校验、幂等、版本守卫与同事务落库。

边界约定：
- 设备身份只来自可信认证（``DeviceBinding``），事件 JSON 不能自带设备或家庭身份；
- 裁剪图字节在这里重新校验真实格式、像素尺寸与 sha256，不信任上传声明；
- 事件、原始帧引用、媒体记录与持久任务在同一事务内写入，提交后才发回执并通知 SSE；
- 幂等身份是 ``event_id`` + ``observed_event_version``，同一版本重发只生效一次并返回同一回执。
"""

import json
import logging
from collections.abc import Sequence
from hashlib import sha256
from typing import Any

from sqlalchemy import or_, select

from app.core.errors import AppError
from app.core.security import new_id
from app.devices.contracts import DeviceBinding, EdgeEventMetadata, EventAccepted
from app.devices.models import EdgeDevice, ReceivedEdgeEvent, ReceivedEdgeFrame
from app.devices.ports import FrameUpload, validate_frame_uploads
from app.devices.service import EDGE_JOB_KIND
from app.jobs.models import Job
from app.jobs.updates import UpdateNotifier
from app.media.models import EdgeEventMedia
from app.media.service import MAX_PHOTO_BYTES, MEDIA_TYPES
from app.sessions.models import Household

SUPPORTED_MEDIA_TYPES = frozenset(MEDIA_TYPES.values())
logger = logging.getLogger("agentfridge.edge_events")


def _accepted(row: ReceivedEdgeEvent) -> EventAccepted:
    return EventAccepted(
        event_id=row.event_id,
        event_version=row.event_version,
        task_id=row.task_id,
        state="queued",
    )


def _version_conflict(message: str, current: int, observed: int) -> AppError:
    return AppError(
        409,
        "VERSION_CONFLICT",
        message,
        details={
            "resource": "food_event",
            "current_version": current,
            "observed_event_version": observed,
        },
    )


class PostgresEdgeEventReceiver:
    """真实 ``EdgeEventReceiver``：只有整笔事务提交后才产生设备可见回执。"""

    def __init__(self, session_factory, notifier: UpdateNotifier | None = None):
        self._sessions = session_factory
        self._notifier = notifier

    def receive(
        self,
        *,
        binding: DeviceBinding,
        metadata: EdgeEventMetadata,
        files: Sequence[FrameUpload],
        idempotency_key: str,
        observed_event_version: int = 0,
        request_id: str = "",
        source: dict[str, Any] | None = None,
    ) -> EventAccepted:
        crop = self._validated_crop(metadata, files)
        frame = metadata.frames[0]
        manifest = metadata.model_dump(mode="json")
        canonical = json.dumps([manifest, source], sort_keys=True, separators=(",", ":"))
        payload_hash = sha256(canonical.encode()).hexdigest()
        request_id = request_id or new_id("req")

        with self._sessions.begin() as db:
            # 与其它家庭写一致：家庭 → 设备 → 事件，读事务不参与该锁序。
            db.connection(execution_options={"isolation_level": "READ COMMITTED"})
            home = db.scalar(
                select(Household).where(Household.id == binding.household_id).with_for_update()
            )
            if home is None:
                raise AppError(404, "NOT_FOUND", "家庭不存在")
            device = db.get(EdgeDevice, binding.device_id, with_for_update=True)
            if device is None or device.household_id != home.id:
                # 认证之后设备被撤销或换绑：事务内再确认一次，不能凭旧绑定写入。
                raise AppError(403, "FORBIDDEN", "设备凭据无效或已撤销")
            previous = db.scalars(
                select(ReceivedEdgeEvent).where(
                    ReceivedEdgeEvent.household_id == home.id,
                    or_(
                        ReceivedEdgeEvent.event_id == metadata.event_id,
                        (ReceivedEdgeEvent.device_id == device.id)
                        & (ReceivedEdgeEvent.idempotency_key == idempotency_key),
                    ),
                )
            ).all()
            if previous:
                row = previous[0]
                if (
                    len(previous) != 1
                    or row.device_id != device.id
                    or row.idempotency_key != idempotency_key
                    or row.payload_hash != payload_hash
                ):
                    raise AppError(409, "IDEMPOTENCY_CONFLICT", "设备事件或幂等键对应了不同内容")
                if row.event_version != 0 or observed_event_version != 0:
                    # 版本 1 起属于人工补录结果，初始采集图不能再覆盖或冒充入库回执。
                    raise _version_conflict(
                        "设备事件已人工补录，初始采集图不再受理",
                        row.event_version,
                        observed_event_version,
                    )
                return _accepted(row)
            if observed_event_version != 0:
                # 初始入库只接受版本 0：版本 1 是人工补录结果，不能再用采集图覆盖。
                raise _version_conflict("新设备事件必须从版本 0 开始", 0, observed_event_version)

            event_id = new_id("edge")
            task_id = new_id("task")
            media_id = new_id("edge_media")
            db.add(
                Job(
                    id=task_id,
                    household_id=home.id,
                    request_id=request_id,
                    kind=EDGE_JOB_KIND,
                    dedupe_key=f"{EDGE_JOB_KIND}:{event_id}",
                    state="queued",
                    payload_ref=event_id,
                )
            )
            db.flush()
            db.add(
                ReceivedEdgeEvent(
                    id=event_id,
                    device_id=device.id,
                    household_id=home.id,
                    event_id=metadata.event_id,
                    event_version=0,
                    task_id=task_id,
                    idempotency_key=idempotency_key,
                    payload_hash=payload_hash,
                    manifest=manifest,
                    source=source,
                    crop=crop,
                )
            )
            db.flush()
            db.add(
                ReceivedEdgeFrame(
                    id=new_id("frame"),
                    household_id=home.id,
                    receipt_id=event_id,
                    frame_id=frame.frame_id,
                    source_frame_id=(source or {}).get("source_frame_id"),
                    media_type=frame.media_type,
                    width=frame.width,
                    height=frame.height,
                    byte_size=frame.byte_size,
                    sha256=frame.sha256,
                    captured_at=frame.captured_at,
                )
            )
            db.add(
                EdgeEventMedia(
                    id=media_id,
                    household_id=home.id,
                    receipt_id=event_id,
                    frame_id=frame.frame_id,
                    media_type=frame.media_type,
                    digest=frame.sha256,
                    byte_size=frame.byte_size,
                )
            )
            receipt = EventAccepted(
                event_id=metadata.event_id, event_version=0, task_id=task_id, state="queued"
            )

        # 事务已提交：此时才允许唤醒 SSE 与发出回执。
        if self._notifier is not None:
            try:
                self._notifier.notify()
            except RuntimeError as exc:
                # 数据已落库，但推送通道不可用：明确报错让设备重试拿同一回执，不假装成功。
                logger.error("edge_event_notify_failed task_id=%s", receipt.task_id)
                raise AppError(
                    503, "UPSTREAM_UNAVAILABLE", "设备事件已落库但状态推送失败，请稍后重试"
                ) from exc
        return receipt

    @staticmethod
    def _validated_crop(metadata: EdgeEventMetadata, files: Sequence[FrameUpload]) -> bytes:
        frame = metadata.frames[0]
        if frame.media_type not in SUPPORTED_MEDIA_TYPES:
            raise AppError(415, "VALIDATION_ERROR", "图片格式不受支持")
        if len(files) != 1 or files[0].frame_id != frame.frame_id:
            raise AppError(422, "VALIDATION_ERROR", "每个设备事件只接受一张与清单一致的裁剪图")
        crop = files[0].content
        if len(crop) > MAX_PHOTO_BYTES:
            raise AppError(413, "VALIDATION_ERROR", "每张图片最多 5MB")
        try:
            validate_frame_uploads(
                metadata.frames, [FrameUpload(frame.frame_id, crop, frame.media_type)]
            )
        except ValueError as exc:
            raise AppError(422, "VALIDATION_ERROR", "图片字节与清单的摘要、尺寸或格式不符") from exc
        return crop
