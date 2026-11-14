"""Capture/analysis decoupling: newest frame wins, never a growing backlog."""

from __future__ import annotations

import time

from edge.threaded import LatestFrame
from support import crossing_frames


def test_drop_oldest_keeps_only_the_newest_frame():
    frames = crossing_frames((40, 40, 85, 90))
    stream = LatestFrame(lambda: iter(frames), max_frames=2)

    produced = list(stream.frames())

    assert [frame.frame_id for frame in produced] == ["f_0003"]
    assert stream.captured == 4
    assert stream.dropped == 3
    assert stream.errors == 0


def test_stream_ends_when_the_source_ends():
    stream = LatestFrame(lambda: iter([]), max_frames=2)

    assert list(stream.frames()) == []


def test_source_failure_is_recorded_not_raised():
    def boom():
        raise RuntimeError("camera gone")
        yield  # pragma: no cover - generator marker

    stream = LatestFrame(boom, max_frames=2)

    assert list(stream.frames()) == []
    assert stream.errors == 1


def test_stop_releases_the_producer_thread():
    def slow():
        for item in crossing_frames((40, 40, 85)):
            time.sleep(0.01)
            yield item

    stream = LatestFrame(slow, max_frames=1)
    stream.start()
    first = next(iter(stream.frames()))
    stream.stop()

    assert first.frame_id.startswith("f_")
    assert stream._thread is None


def test_max_frames_must_be_positive():
    import pytest

    with pytest.raises(ValueError):
        LatestFrame(lambda: iter([]), max_frames=0)
