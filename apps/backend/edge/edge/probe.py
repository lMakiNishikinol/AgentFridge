"""M0 environment probe: can this phone run the edge program at all?

Writes one JSON report so the answer is evidence, not an impression. The report
is deliberately boring: device identity, opencv capability, real decoded frame
rate and the camera app's declared stream properties.
"""

from __future__ import annotations

import json
import platform
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _run(command: list[str], timeout: float = 10.0) -> str | None:
    if shutil.which(command[0]) is None:
        return None
    try:
        completed = subprocess.run(
            command, capture_output=True, text=True, timeout=timeout, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    return completed.stdout.strip() or None


def device_info() -> dict[str, Any]:
    return {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "model": _run(["getprop", "ro.product.model"]),
        "android": _run(["getprop", "ro.build.version.release"]),
        "abi": _run(["getprop", "ro.product.cpu.abi"]),
        "soc": _run(["getprop", "ro.soc.model"]),
        "meminfo_kb": _meminfo(),
    }


def _meminfo() -> int | None:
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1])
    except OSError:
        return None
    return None


def capability_report() -> dict[str, Any]:
    report: dict[str, Any] = {
        "cv2": False,
        "numpy": False,
        "supervision": False,
        "dnn": False,
        "ffmpeg_backend": False,
    }
    try:
        import numpy  # type: ignore[import-not-found]

        report["numpy"] = numpy.__version__
    except Exception:  # noqa: BLE001
        pass
    try:
        import cv2  # type: ignore[import-not-found]

        report["cv2"] = cv2.__version__
        build = cv2.getBuildInformation()
        report["dnn"] = "DNN" in build
        report["ffmpeg_backend"] = "FFMPEG" in build
    except Exception as exc:  # noqa: BLE001
        report["cv2_error"] = str(exc)
    try:
        import supervision  # type: ignore[import-not-found]

        report["supervision"] = getattr(supervision, "__version__", "unknown")
    except Exception:  # noqa: BLE001
        pass
    return report


def stream_report(url: str, *, seconds: float = 10.0) -> dict[str, Any]:
    """Read the real stream and report decoded frames per second."""
    try:
        import cv2  # type: ignore[import-not-found]
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"cv2 不可用: {exc}"}

    capture = cv2.VideoCapture(url, cv2.CAP_FFMPEG)
    if not capture.isOpened():
        capture.release()
        return {"ok": False, "error": "无法打开视频源"}
    try:
        capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    except Exception:  # noqa: BLE001
        pass

    started = time.monotonic()
    frames = 0
    width = height = 0
    first_ts: float | None = None
    last_ts: float | None = None
    while time.monotonic() - started < seconds:
        ok, array = capture.read()
        if not ok or array is None:
            break
        now = time.monotonic()
        first_ts = first_ts if first_ts is not None else now
        last_ts = now
        frames += 1
        height, width = int(array.shape[0]), int(array.shape[1])
    capture.release()

    elapsed = (last_ts - first_ts) if first_ts is not None and last_ts is not None else 0.0
    fps = (frames - 1) / elapsed if elapsed > 0 and frames > 1 else 0.0
    return {
        "ok": frames > 1,
        "url": url,
        "frames": frames,
        "elapsed_s": round(elapsed, 3),
        "fps": round(fps, 2),
        "width": width,
        "height": height,
        "meets_over_720p": width > 1280 and height > 720 if width and height else False,
        "meets_12fps": fps >= 12.0,
    }


def ffprobe_report(url: str) -> dict[str, Any] | None:
    output = _run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=codec_name,width,height,avg_frame_rate",
            "-of",
            "default=noprint_wrappers=1",
            url,
        ],
        timeout=15.0,
    )
    if output is None:
        return None
    parsed: dict[str, str] = {}
    for line in output.splitlines():
        key, _, value = line.partition("=")
        parsed[key.strip()] = value.strip()
    return parsed


def build_report(url: str | None, *, seconds: float) -> dict[str, Any]:
    report: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "device": device_info(),
        "capabilities": capability_report(),
        "gate": {"over_720p": False, "at_least_12fps": False, "passed": False},
    }
    if url:
        stream = stream_report(url, seconds=seconds)
        report["stream"] = stream
        report["ffprobe"] = ffprobe_report(url)
        report["gate"] = {
            "over_720p": bool(stream.get("meets_over_720p")),
            "at_least_12fps": bool(stream.get("meets_12fps")),
            "passed": bool(stream.get("meets_over_720p") and stream.get("meets_12fps")),
        }
    return report


def write_report(path: str | Path, report: dict[str, Any]) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target
