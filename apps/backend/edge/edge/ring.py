"""Bounded frame ring: newest frame wins, memory and disk never grow forever."""

from __future__ import annotations

from collections import deque
from collections.abc import Iterator

from .types import Frame


class FrameRing:
    """Keep the most recent frames under both a count and a byte budget."""

    def __init__(self, *, max_frames: int, max_bytes: int) -> None:
        if max_frames <= 0 or max_bytes <= 0:
            raise ValueError("RING_LIMIT_INVALID")
        self._frames: deque[Frame] = deque()
        self._max_frames = max_frames
        self._max_bytes = max_bytes
        self._bytes = 0

    def __len__(self) -> int:
        return len(self._frames)

    @property
    def nbytes(self) -> int:
        return self._bytes

    def push(self, frame: Frame) -> None:
        self._frames.append(frame)
        self._bytes += frame.byte_size
        while self._frames and (
            len(self._frames) > self._max_frames or self._bytes > self._max_bytes
        ):
            dropped = self._frames.popleft()
            self._bytes -= dropped.byte_size

    def latest(self) -> Frame | None:
        return self._frames[-1] if self._frames else None

    def get(self, frame_id: str) -> Frame | None:
        for frame in reversed(self._frames):
            if frame.frame_id == frame_id:
                return frame
        return None

    def replace(self, frame: Frame) -> None:
        """Refresh an already-buffered frame (e.g. after detections arrive)."""
        for index in range(len(self._frames) - 1, -1, -1):
            if self._frames[index].frame_id == frame.frame_id:
                self._bytes += frame.byte_size - self._frames[index].byte_size
                self._frames[index] = frame
                while self._frames and (
                    len(self._frames) > self._max_frames or self._bytes > self._max_bytes
                ):
                    dropped = self._frames.popleft()
                    self._bytes -= dropped.byte_size
                return

    def __iter__(self) -> Iterator[Frame]:
        return iter(tuple(self._frames))

    def clear(self) -> None:
        self._frames.clear()
        self._bytes = 0
