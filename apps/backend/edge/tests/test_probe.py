"""M0 probe report shape (no camera or opencv required)."""

from __future__ import annotations

import json

from edge.probe import build_report, capability_report, device_info, ffprobe_report, write_report


def test_device_info_reports_platform_facts():
    info = device_info()

    assert info["platform"]
    assert "machine" in info and "python" in info
    assert "model" in info and "android" in info


def test_capability_report_is_honest_about_missing_vision_stack():
    report = capability_report()

    assert set(report) >= {"cv2", "numpy", "supervision", "dnn", "ffmpeg_backend"}
    # This suite runs without opencv by design; the report must say so, not crash.
    if report["cv2"] is False:
        assert "cv2_error" in report


def test_report_without_a_source_has_no_gate_claim(tmp_path):
    report = build_report(None, seconds=0.1)

    assert report["gate"] == {"over_720p": False, "at_least_12fps": False, "passed": False}
    assert "stream" not in report
    assert report["generated_at"]

    path = write_report(tmp_path / "probe.json", report)
    assert json.loads(path.read_text(encoding="utf-8"))["device"]["platform"]


def test_stream_report_fails_cleanly_without_a_stream():
    report = build_report("http://127.0.0.1:9/video", seconds=0.2)

    assert report["gate"]["passed"] is False
    assert report["stream"]["ok"] is False


def test_ffprobe_absent_is_not_an_error():
    result = ffprobe_report("http://127.0.0.1:9/video")

    assert result is None or isinstance(result, dict)
