"""CLI: selftest / inspect / probe work without camera, model or opencv."""

from __future__ import annotations

import json

from edge.cli import main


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
