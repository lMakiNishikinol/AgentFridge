"""Frame sources: live stream over opencv, or a replay file.

Termux cannot reach Camera2, so the camera side is always an HTTP/RTSP endpoint
(or a file in replay). Reading is separated from analysing: this module only
produces encoded frames with a capture timestamp.
"""

from __future__ import annotations

import math
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from .imaging import encode, require_cv2
from .types import Frame


def _frame_id(at: datetime, counter: int) -> str:
    return f"f_{at.strftime('%Y%m%dT%H%M%S')}_{counter:06d}"


class CaptureError(RuntimeError):
    """A source that cannot be used with the requested capture settings."""


def _replay_offsets(capture, cv2) -> Iterator[float]:
    fps = capture.get(cv2.CAP_PROP_FPS)
    step_ms = 1000 / fps if math.isfinite(fps) and fps > 0 else None
    previous = None
    while True:
        offset = capture.get(cv2.CAP_PROP_POS_MSEC)
        if not math.isfinite(offset) or offset < 0 or (previous is not None and offset <= previous):
            if previous is None:
                offset = 0.0
            elif step_ms is not None:
                offset = previous + step_ms
            else:
                raise CaptureError("录像缺少可用的帧时间戳和帧率")
        previous = offset
        yield offset


@dataclass
class Cv2Source:
    url: str | None = None
    replay: str | None = None
    reconnect_backoff_s: float = 2.0
    max_reconnect_backoff_s: float = 30.0
    read_timeout_s: float = 5.0
    jpeg_quality: int = 88
    logger: Any = None
    _counter: int = field(default=0, init=False, repr=False)

    def __post_init__(self) -> None:
        if not self.replay and not self.url:
            raise ValueError("需要 url 或 replay 之一")

    @property
    def target(self) -> str:
        return self.replay or self.url or ""

    def _open(self, cv2):
        if self.replay:
            return cv2.VideoCapture(self.target, cv2.CAP_FFMPEG)
        if not 0.001 <= self.read_timeout_s <= (2**31 - 1) / 1000:
            raise CaptureError("source.read_timeout_s 超出 OpenCV 支持的范围")
        timeout_ms = int(self.read_timeout_s * 1000)
        try:
            params = [
                cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, timeout_ms,
                cv2.CAP_PROP_READ_TIMEOUT_MSEC, timeout_ms,
            ]
            return cv2.VideoCapture(self.target, cv2.CAP_FFMPEG, params)
        except (AttributeError, TypeError) as exc:
            raise CaptureError("当前 OpenCV 缺少 FFmpeg 打开和读取超时支持") from exc

    def frames(self) -> Iterator[Frame]:
        cv2 = require_cv2()
        try:
            build = cv2.getBuildInformation()
            self._log(
                "info",
                "capture_backend",
                target=self.target,
                ffmpeg="FFMPEG" in build,
                dnn="DNN" in build,
            )
        except Exception:  # noqa: BLE001 - build info is optional
            pass
        attempt = 0
        while True:
            capture = self._open(cv2)
            if not capture.isOpened():
                capture.release()
                if self.replay:
                    raise CaptureError(f"无法打开回放文件: {self.target}")
                attempt += 1
                delay = min(self.max_reconnect_backoff_s, self.reconnect_backoff_s * attempt)
                self._log("warning", "source_open_failed", target=self.target, retry_in=delay)
                time.sleep(delay)
                continue

            attempt = 0
            self._log("info", "source_open", target=self.target)
            try:
                replay_started_at = datetime.now(timezone.utc) if self.replay else None
                offsets = _replay_offsets(capture, cv2) if self.replay else None
                while True:
                    ok, array = capture.read()
                    if not ok or array is None:
                        break
                    at = datetime.now(timezone.utc)
                    if replay_started_at is not None and offsets is not None:
                        at = replay_started_at + timedelta(milliseconds=next(offsets))
                    try:
                        payload = encode(cv2, array, self.jpeg_quality)
                    except ValueError:
                        continue
                    self._counter += 1
                    yield Frame(
                        frame_id=_frame_id(at, self._counter),
                        captured_at=at,
                        width=int(array.shape[1]),
                        height=int(array.shape[0]),
                        image=payload,
                    )
            finally:
                capture.release()
            if self.replay:
                self._log("info", "replay_finished", frames=self._counter)
                return
            attempt += 1
            delay = min(self.max_reconnect_backoff_s, self.reconnect_backoff_s * attempt)
            self._log("warning", "source_read_failed", retry_in=delay)
            time.sleep(delay)

    def _log(self, level: str, event: str, **fields: Any) -> None:
        if self.logger is not None:
            getattr(self.logger, level, self.logger.info)(event, **fields)
