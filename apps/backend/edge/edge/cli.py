"""Command line entry: probe / selftest / inspect / replay / run."""

from __future__ import annotations

import argparse
import json
import sys
from contextlib import ExitStack, closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import __version__


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fridge-edge",
        description="AgentFridge 边缘取流 + YOLO/跟踪/裁剪（本地事件包，不依赖云端）",
    )
    parser.add_argument("--version", action="version", version=f"fridge-edge {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    probe = sub.add_parser("probe", help="M0 环境探测，输出 JSON 报告")
    probe.add_argument("--source", default=None, help="视频源 URL，例如 http://127.0.0.1:8080/video")
    probe.add_argument("--seconds", type=float, default=10.0)
    probe.add_argument("--out", default="probe.json")
    probe.set_defaults(func=_cmd_probe)

    selftest = sub.add_parser("selftest", help="不接相机/模型的本地打包自检")
    selftest.add_argument("--data-dir", default="edge-data")
    selftest.set_defaults(func=_cmd_selftest)

    inspect = sub.add_parser("inspect", help="校验已发布事件包")
    inspect.add_argument("--data-dir", default="edge-data")
    inspect.set_defaults(func=_cmd_inspect)

    upload = sub.add_parser("upload", help="把本地待发单图事件提交到 W04")
    upload.add_argument("--config", required=True)
    upload.add_argument("--url", required=True)
    upload.add_argument("--limit", type=int, default=20)
    upload.set_defaults(func=_cmd_upload)

    replay = sub.add_parser("replay", help="用录像回放跑完整判定")
    replay.add_argument("--video", required=True)
    replay.add_argument("--config", required=True)
    replay.add_argument("--max-frames", type=int, default=None)
    replay.set_defaults(func=_cmd_replay)

    run = sub.add_parser("run", help="接实时视频源运行")
    run.add_argument("--config", required=True)
    run.add_argument("--max-frames", type=int, default=None)
    run.set_defaults(func=_cmd_run)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


# --------------------------------------------------------------------------
def _cmd_probe(args: argparse.Namespace) -> int:
    from .probe import build_report, write_report

    report = build_report(args.source, seconds=args.seconds)
    path = write_report(args.out, report)
    print(json.dumps({"report": str(path), "gate": report["gate"]}, ensure_ascii=False))
    return 0 if (report["gate"]["passed"] or not args.source) else 1


def _cmd_selftest(args: argparse.Namespace) -> int:
    """Prove the packaging path end to end without camera, model or opencv."""
    from .config import default_config
    from .logs import NullLogger
    from .pipeline import Pipeline
    from .publish import Publisher
    from .synthetic import SyntheticCropper
    from .tracker import PassthroughTracker

    config = default_config(args.data_dir)
    publisher = Publisher(config.publish, logger=NullLogger())
    stale = publisher.ensure_layout()
    pipeline = Pipeline(
        config=config,
        tracker=PassthroughTracker(),
        cropper=SyntheticCropper(),
        publisher=publisher,
        detector_version="selftest-detector-416",
        tracker_version="selftest-tracker",
        logger=NullLogger(),
        media_type="image/png",
    )
    frames = _selftest_frames()
    outcomes = []
    for frame in frames:
        outcomes.extend(pipeline.step(frame))
    published = [outcome for outcome in outcomes if outcome.published]
    errors = [
        outcome.error
        for outcome in outcomes
        if outcome.error and not outcome.error.startswith("not_published")
    ]
    report: dict[str, object] = {
        "frames": len(frames),
        "confirmed": sum(1 for outcome in outcomes if outcome.decision.confirmed),
        "published": len(published),
        "errors": errors,
        "stale_temp_removed": stale,
        "state_db": str(publisher.root / "state.db"),
        "events": [str(outcome.path) for outcome in published],
    }
    ok = len(published) == 1 and not errors
    if published:
        try:
            report["contract_mode"] = publisher.verify(published[0].path.name)  # type: ignore[union-attr]
        except Exception as exc:  # noqa: BLE001
            report["verify_error"] = str(exc)
            ok = False
    report["ok"] = ok
    print(json.dumps(report, ensure_ascii=False))
    return 0 if ok else 1


def _selftest_frames():
    """Six frames walking one track outside -> gate -> inside (two obs per zone)."""
    from .synthetic import make_png
    from .types import Box, Detection, Frame

    base = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    image = make_png(320, 180)
    centers = (40, 40, 85, 90, 130, 135)
    frames = []
    for index, center_y in enumerate(centers):
        detection = Detection(
            box=Box(140, center_y - 30, 180, center_y + 30),
            confidence=0.8,
            class_id=39,
            label="bottle",
            track_id="trk_selftest",
        )
        frames.append(
            Frame(
                frame_id=f"selftest_{index}",
                captured_at=base + timedelta(seconds=index),
                width=320,
                height=180,
                image=image,
                media_type="image/png",
                detections=(detection,),
            )
        )
    return frames


def _cmd_inspect(args: argparse.Namespace) -> int:
    from .publish import verify_packet_dir

    events = Path(args.data_dir) / "events"
    if not events.is_dir():
        print(json.dumps({"ok": False, "error": f"目录不存在: {events}"}, ensure_ascii=False))
        return 1
    results = []
    ok = True
    for packet in sorted(entry for entry in events.iterdir() if entry.is_dir()):
        try:
            mode = verify_packet_dir(packet)
            results.append({"event_id": packet.name, "contract_mode": mode, "ok": True})
        except Exception as exc:  # noqa: BLE001
            ok = False
            results.append({"event_id": packet.name, "ok": False, "error": str(exc)})
    print(json.dumps({"ok": ok, "checked": len(results), "packets": results}, ensure_ascii=False))
    return 0 if ok else 1


def _cmd_replay(args: argparse.Namespace) -> int:
    return _run(args.config, replay=args.video, max_frames=args.max_frames)


def _cmd_upload(args: argparse.Namespace) -> int:
    import os

    from .config import Config
    from .publish import Publisher
    from .upload import drain

    publisher = Publisher(Config.from_toml(args.config).publish)
    if args.limit <= 0 or not (publisher.root / "state.db").is_file():
        print(json.dumps({"ok": False, "error": "需要已初始化的 outbox 和正数 limit"}, ensure_ascii=False))
        return 2
    try:
        result = drain(publisher, args.url, os.environ.get("AF_EDGE_DEVICE_TOKEN", ""), limit=args.limit)
    except ValueError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


def _cmd_run(args: argparse.Namespace) -> int:
    return _run(args.config, replay=None, max_frames=args.max_frames)


def _run(config_path: str, *, replay: str | None, max_frames: int | None) -> int:
    from .capture import CaptureError, Cv2Source
    from .config import Config
    from .detector import YoloOnnxDetector
    from .flow import SparseObjectFlow
    from .imaging import Cv2Cropper
    from .logs import JsonlLogger
    from .motion import Mog2Motion
    from .pipeline import Pipeline
    from .publish import Publisher
    from .runtime import Runner
    from .thermal import ThermalMonitor
    from .threaded import LatestFrame
    from .tracker import make_tracker

    config = Config.from_toml(config_path)
    if replay is None and not config.source.url:
        print(json.dumps({"ok": False, "error": "配置缺少 [source].url；实时运行需要视频源"}, ensure_ascii=False))
        return 2
    data_dir = Path(config.publish.data_dir)
    logger = JsonlLogger(data_dir / "edge.jsonl", level=config.log_level)
    detector_path = Path(config.detector.model_path)
    if not detector_path.exists():
        print(json.dumps({"ok": False, "error": f"模型不存在: {detector_path}"}, ensure_ascii=False))
        return 2

    publisher = Publisher(config.publish, logger=logger)
    publisher.ensure_layout()
    detector = YoloOnnxDetector(
        model_path=str(detector_path),
        input_size=config.detector.input_size,
        confidence=config.detector.confidence,
        low_confidence=config.detector.low_confidence,
        iou=config.detector.iou,
        threads=config.detector.threads,
        person_class_ids=config.detector.person_class_ids,
    )
    pipeline = Pipeline(
        config=config,
        tracker=make_tracker(config.analysis.tracker, max_age_s=config.zone.max_gap_s),
        cropper=Cv2Cropper(),
        publisher=publisher,
        detector_version=detector.version,
        tracker_version=f"{config.analysis.tracker}-v2-flow3",
        logger=logger,
    )
    source = Cv2Source(
        url=None if replay else config.source.url,
        replay=replay,
        reconnect_backoff_s=config.source.reconnect_backoff_s,
        max_reconnect_backoff_s=config.source.max_reconnect_backoff_s,
        read_timeout_s=config.source.read_timeout_s,
        jpeg_quality=config.select.jpeg_quality,
        logger=logger,
    )
    try:
        motion = Mog2Motion(
            thumb_width=config.analysis.thumb_width,
            thumb_height=config.analysis.thumb_height,
            min_area_norm=config.analysis.motion_min_area_norm,
        )
    except Exception as exc:  # noqa: BLE001 - motion is optional, detection still runs
        logger.warning("motion_unavailable", error=str(exc))
        motion = None
    stream = LatestFrame(source.frames, max_frames=2, logger=logger) if replay is None else None
    try:
        with ExitStack() as resources:
            if stream is None:
                replay_frames = resources.enter_context(closing(source.frames()))

                def source_frames():
                    return replay_frames
            else:
                resources.callback(stream.stop)
                source_frames = stream.frames
            runner = Runner(
                config=config,
                pipeline=pipeline,
                source_frames=source_frames,
                detector=detector,
                motion=motion,
                flow=SparseObjectFlow(person_class_ids=config.detector.person_class_ids),
                thermal_monitor=ThermalMonitor() if stream is not None else None,
                logger=logger,
                replay=replay is not None,
            )
            stats = runner.run(max_frames=max_frames)
    except CaptureError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    logger.info(
        "capture_stats",
        captured=stream.captured if stream is not None else stats.frames,
        dropped=stream.dropped if stream is not None else 0,
    )
    if stream is not None and stream.errors:
        print(json.dumps({"ok": False, "error": "视频采集失败，请检查 edge.jsonl"}, ensure_ascii=False))
        return 1
    print(json.dumps({"ok": True, "stats": stats.as_dict()}, ensure_ascii=False))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
