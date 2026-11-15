"""Capture/analysis decoupling: newest frame wins.

Reading a live MJPEG stream and running inference in the same loop means the
next decode waits for the current inference, so a slow model silently lowers the
*effective capture rate*. This producer thread keeps reading and keeps only the
latest frames, dropping older ones on purpose: for entry detection a stale frame
is worse than a skipped one.
"""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from typing import Any

from .types import Frame


@dataclass
class LatestFrame:
    frames_factory: Callable[[], Iterable[Frame]]
    max_frames: int = 2
    name: str = "capture"
    logger: Any = None
    captured: int = field(default=0, init=False)
    dropped: int = field(default=0, init=False)
    errors: int = field(default=0, init=False)
    _items: deque[Frame] = field(default_factory=deque, init=False, repr=False)
    _condition: threading.Condition = field(default_factory=threading.Condition, init=False, repr=False)
    _thread: threading.Thread | None = field(default=None, init=False, repr=False)
    _closed: bool = field(default=False, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.max_frames < 1:
            raise ValueError("max_frames 至少为 1")

    def start(self) -> LatestFrame:
        if self._thread is None:
            self._thread = threading.Thread(target=self._produce, name=self.name, daemon=True)
            self._thread.start()
        return self

    def stop(self) -> None:
        self._closed = True
        with self._condition:
            self._condition.notify_all()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        self._thread = None

    def _produce(self) -> None:
        try:
            for frame in self.frames_factory():
                with self._condition:
                    if self._closed:
                        return
                    while len(self._items) >= self.max_frames:
                        self._items.popleft()
                        self.dropped += 1
                    self._items.append(frame)
                    self.captured += 1
                    self._condition.notify()
        except Exception as exc:  # noqa: BLE001 - the consumer must see the stream end
            self.errors += 1
            self._log("error", "capture_failed", error=str(exc))
        finally:
            with self._condition:
                self._closed = True
                self._condition.notify_all()

    def frames(self) -> Iterator[Frame]:
        """Yield the newest available frame, discarding anything older."""
        self.start()
        while True:
            with self._condition:
                while not self._items and not self._closed:
                    self._condition.wait(timeout=0.5)
                if not self._items:
                    return
                frame = self._items.pop()
                stale = len(self._items)
                self._items.clear()
                self.dropped += stale
            if stale:
                self._log("debug", "frames_dropped", dropped=stale)
            yield frame

    def _log(self, level: str, event: str, **fields: Any) -> None:
        if self.logger is not None:
            getattr(self.logger, level, self.logger.info)(event, **fields)
