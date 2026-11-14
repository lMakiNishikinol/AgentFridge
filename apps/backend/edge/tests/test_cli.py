"""CLI: selftest / inspect / probe work without camera, model or opencv."""

from __future__ import annotations

import json
from types import SimpleNamespace

from edge.cli import main
from edge.pipeline import Pipeline
from edge.synthetic import SyntheticCropper
from edge.tracker import PassthroughTracker
from support import crossing_frames


def test_selftest_publishes_and_verifies_one_packet(tmp_path, capsys):
    assert main(["selftest", "--data-dir", str(tmp_path)]) == 0
    report = json.loads(capsys.readouterr().out.strip().splitlines()[-1])

    assert report["ok"] is True
    assert report["published"] == 1
    assert report["confirmed"] == 1
    assert report["contract_mode"] == "strict"
    assert report["errors"] == []

    event_dir = tmp_path / "events" / report["events"][0].split("events")[-1].strip("\\/")
    assert (event_dir / "metadata.json").is_file()


def test_inspect_passes_then_catches_tampering(tmp_path, capsys):
    assert main(["selftest", "--data-dir", str(tmp_path)]) == 0
    capsys.readouterr()

    assert main(["inspect", "--data-dir", str(tmp_path)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] is True and report["checked"] == 1

    packet = next((tmp_path / "events").iterdir())
    (packet / "metadata.json").write_text("{}", encoding="utf-8")
    assert main(["inspect", "--data-dir", str(tmp_path)]) == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False


def test_inspect_reports_a_missing_data_dir(tmp_path, capsys):
    assert main(["inspect", "--data-dir", str(tmp_path / "absent")]) == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False


def test_probe_without_a_source_writes_a_report(tmp_path, capsys):
    out = tmp_path / "probe.json"
    assert main(["probe", "--out", str(out)]) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["gate"]["passed"] is False
    assert json.loads(out.read_text(encoding="utf-8"))["capabilities"]


def test_run_refuses_a_missing_model(tmp_path, capsys):
    config = tmp_path / "config.toml"
    missing = (tmp_path / "absent.onnx").as_posix()
    data_dir = (tmp_path / "data").as_posix()
    config.write_text(
        "\n".join(
            [
                "[source]",
                'url = "http://127.0.0.1:9/video"',
                "[detector]",
                f'model_path = "{missing}"',
                "[publish]",
                f'data_dir = "{data_dir}"',
            ]
        ),
        encoding="utf-8",
    )

    assert main(["run", "--config", str(config)]) == 2
    assert json.loads(capsys.readouterr().out)["ok"] is False


def test_replay_consumes_full_crossing_in_media_time(tmp_path, monkeypatch, capsys):
    frames = crossing_frames((40, 40, 85, 90, 130, 135))
    analysed = []
    capture_options = {}

    def source(**options):
        capture_options.update(options)
        return SimpleNamespace(frames=lambda: (frame for frame in frames))

    class Detector:
        version = "test"

        def __init__(self, **options):
            pass

        def detect(self, frame):
            analysed.append(frame.frame_id)
            return list(frame.detections)

    def no_motion(**options):
        return None

    monkeypatch.setattr("edge.capture.Cv2Source", source)
    monkeypatch.setattr("edge.detector.YoloOnnxDetector", Detector)
    monkeypatch.setattr("edge.motion.Mog2Motion", no_motion)
    monkeypatch.setattr("edge.tracker.make_tracker", lambda *args, **kwargs: PassthroughTracker())
    # The test source emits real PNGs. Use the corresponding cropper and packet media type.
    def pipeline(**options):
        options.update(cropper=SyntheticCropper(), media_type="image/png")
        return Pipeline(**options)

    monkeypatch.setattr("edge.pipeline.Pipeline", pipeline)
    model = tmp_path / "test.onnx"
    model.touch()
    config = tmp_path / "config.toml"
    config.write_text(
        f'[source]\nread_timeout_s = 0.7\n[detector]\nmodel_path = "{model.as_posix()}"\n'
        f'[publish]\ndata_dir = "{(tmp_path / "data").as_posix()}"\n',
        encoding="utf-8",
    )

    assert main(["replay", "--video", "synthetic.mp4", "--config", str(config)]) == 0
    report = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert report["stats"]["frames"] == len(frames)
    assert analysed == [frame.frame_id for frame in frames]
    assert report["stats"]["published"] == 1
    assert capture_options["read_timeout_s"] == 0.7
