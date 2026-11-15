from types import SimpleNamespace

from edge.capture import Cv2Source


def test_live_timeout_is_passed_to_ffmpeg_at_open(monkeypatch):
    opened = []

    class Capture:
        def __init__(self, *options):
            opened.append(options)

        def isOpened(self):
            return True

        def read(self):
            return True, SimpleNamespace(shape=(48, 64))

        def release(self):
            opened.append("released")

    cv2 = SimpleNamespace(VideoCapture=Capture, CAP_FFMPEG=1900,
                          CAP_PROP_OPEN_TIMEOUT_MSEC=53, CAP_PROP_READ_TIMEOUT_MSEC=54)
    monkeypatch.setattr("edge.capture.require_cv2", lambda: cv2)
    monkeypatch.setattr("edge.capture.encode", lambda *args: b"frame")

    stream = Cv2Source(url="http://127.0.0.1/video", read_timeout_s=0.75).frames()
    assert next(stream).width == 64
    stream.close()
    assert opened == [("http://127.0.0.1/video", 1900, [53, 750, 54, 750]), "released"]


def test_replay_uses_frame_positions_and_falls_back_to_fps(monkeypatch):
    offsets = [0, 150, 150, 500]
    released = []

    class Capture:
        index = -1

        def isOpened(self):
            return True

        def read(self):
            self.index += 1
            return self.index < len(offsets), SimpleNamespace(shape=(48, 64))

        def get(self, prop):
            return 10.0 if prop == cv2.CAP_PROP_FPS else offsets[self.index]

        def release(self):
            released.append(True)

    cv2 = SimpleNamespace(VideoCapture=lambda *args: Capture(), CAP_FFMPEG=1900,
                          CAP_PROP_POS_MSEC=0, CAP_PROP_FPS=5)
    monkeypatch.setattr("edge.capture.require_cv2", lambda: cv2)
    monkeypatch.setattr("edge.capture.encode", lambda *args: b"frame")

    frames = list(Cv2Source(replay="synthetic.mp4").frames())
    start = frames[0].captured_at
    assert [(frame.captured_at - start).total_seconds() for frame in frames] == [0, 0.15, 0.25, 0.5]
    assert released == [True]
