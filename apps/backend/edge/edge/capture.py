"""Frame sources: live stream over opencv, or a replay file.

Termux cannot reach Camera2, so the camera side is always an HTTP/RTSP endpoint
(or a file in replay). Reading is separated from analysing: this module only
produces encoded frames with a capture timestamp.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from .imaging import encode, require_cv2
from .types import Frame


def _frame_id(at: datetime, counter: int) -> str:
    return f"f_{at.strftime('%Y%m%dT%H%M%S')}_{counter:06d}"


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
            capture = cv2.VideoCapture(self.target, cv2.CAP_FFMPEG)
            timeout_ms = int(self.read_timeout_s * 1000)
            for prop, value in (
                (getattr(cv2, "CAP_PROP_BUFFERSIZE", None), 1),
                (getattr(cv2, "CAP_PROP_OPEN_TIMEOUT_MSEC", None), timeout_ms),
                (getattr(cv2, "CAP_PROP_READ_TIMEOUT_MSEC", None), timeout_ms),
            ):
                if prop is None:
                    continue
                try:
                    capture.set(prop, value)
                except Exception:  # noqa: BLE001 - unsupported on some backends
                    pass
            if not capture.isOpened():
                capture.release()
                if self.replay:
                    raise RuntimeError(f"无法打开回放文件: {self.target}")
                attempt += 1
                delay = min(self.max_reconnect_backoff_s, self.reconnect_backoff_s * attempt)
                self._log("warning", "source_open_failed", target=self.target, retry_in=delay)
                time.sleep(delay)
                continue

            attempt = 0
            self._log("info", "source_open", target=self.target)
            while True:
                ok, array = capture.read()
                if not ok or array is None:
                    break
                try:
                    payload = encode(cv2, array, self.jpeg_quality)
                except ValueError:
                    continue
                at = datetime.now(timezone.utc)
                self._counter += 1
                yield Frame(
                    frame_id=_frame_id(at, self._counter),
                    captured_at=at,
                    width=int(array.shape[1]),
                    height=int(array.shape[0]),
                    image=payload,
                )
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
