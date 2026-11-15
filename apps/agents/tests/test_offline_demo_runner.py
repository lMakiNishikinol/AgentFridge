"""Launcher-only regressions; no third-party providers or database connections."""
import json
import runpy
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / 'docs/协作/食品分析/交付/verify_local_pipeline.py'


def load(monkeypatch, output, *extra, workspace_root=ROOT):
    if workspace_root != ROOT:
        (workspace_root / 'apps/agents').mkdir(parents=True, exist_ok=True)
        (workspace_root / 'apps/backend').mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(sys, 'argv', [str(SCRIPT), 'run', '--workspace-root', str(workspace_root),
                                    '--output-dir', str(output), *extra])
    return runpy.run_path(str(SCRIPT))


def test_missing_interpreter_failure_cannot_reuse_old_success(monkeypatch, tmp_path):
    output = tmp_path / 'outputs'
    output.mkdir()
    (output / 'fresh-analysis-pipeline.result.json').write_text('{"status":"passed"}')
    for _ in range(2):
        module = load(monkeypatch, output, '--agent-python', str(tmp_path / 'missing-python'),
                      workspace_root=tmp_path)
        assert module['run_pipeline']() == 1
    reports = list((output / 'runs').glob('*/summary.json'))
    assert len(reports) == 2
    assert all(json.loads(p.read_text(encoding='utf-8'))['status'] == 'failed' for p in reports)
    assert all(not json.loads(p.read_text(encoding='utf-8'))['stages'] for p in reports)


def test_output_cannot_escape_workspace(monkeypatch):
    with pytest.raises(ValueError, match='inside workspace'):
        load(monkeypatch, ROOT.parent / 'not-inside-demo-root')


def test_c_drive_root_rejected_before_creating_outputs(monkeypatch):
    if sys.platform != 'win32':
        pytest.skip('Windows drive boundary')
    monkeypatch.setattr(sys, 'argv', [str(SCRIPT), 'run', '--workspace-root', 'C:/forbidden',
                                    '--output-dir', 'C:/forbidden/output'])
    with pytest.raises(ValueError, match='C drive'):
        runpy.run_path(str(SCRIPT))


def test_failed_dependency_check_does_not_start_phases(monkeypatch, tmp_path):
    module = load(monkeypatch, tmp_path, '--agent-python', sys.executable,
                  '--backend-python', sys.executable, workspace_root=tmp_path)
    calls = []

    def missing(command, **kwargs):
        calls.append(command)
        kwargs['stdout'].write('{"missing_dependencies":["fridge_agents"]}\n')
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(subprocess, 'run', missing)
    assert module['run_pipeline']() == 1
    report = json.loads(next((tmp_path / 'runs').glob('*/summary.json')).read_text(encoding='utf-8'))
    assert len(calls) == 1
    assert report['stages'][0]['stage'] == 'preflight-agent'
    assert report['status'] == 'failed'


@pytest.mark.parametrize('timeout', [False, True])
@pytest.mark.parametrize('with_edge', [False, True])
def test_failure_stops_pipeline_and_records_logs(monkeypatch, tmp_path, timeout, with_edge):
    output = tmp_path / 'output'
    extra = ('--with-edge',) if with_edge else ()
    module = load(monkeypatch, output, '--agent-python', sys.executable,
                  '--backend-python', sys.executable, *extra, workspace_root=tmp_path)
    calls = []

    def execute(command, **kwargs):
        calls.append(command)
        kwargs['stdout'].write(json.dumps({'python': command[0], 'module_origins': {},
                                          'missing_dependencies': []}) + '\n')
        assert command[1:3] == ['-B', '-c']
        assert kwargs['shell'] is False
        assert 'PYTHONPATH' not in kwargs['env']
        assert kwargs['env']['LANGSMITH_TRACING'] == 'false'
        for key in ('TEMP', 'TMP', 'APPDATA', 'LOCALAPPDATA', 'PIP_CACHE_DIR'):
            assert Path(kwargs['env'][key]).is_relative_to(output)
        if len(calls) == 3:  # after both dependency checks, fail at the first phase
            if timeout:
                raise subprocess.TimeoutExpired(command, kwargs['timeout'])
            return SimpleNamespace(returncode=7)
        return SimpleNamespace(returncode=0)

    monkeypatch.setenv('PYTHONPATH', 'untrusted-external-path')
    monkeypatch.setattr(subprocess, 'run', execute)
    assert module['run_pipeline']() == 1
    report_path = next((output / 'runs').glob('*/summary.json'))
    report = json.loads(report_path.read_text(encoding='utf-8'))
    assert len(calls) == 3
    assert report['status'] == 'failed'
    assert report['stages'][-1]['stage'] == ('edge' if with_edge else 'vision')
    assert report['stages'][-1]['status'] == 'failed'
    assert all(Path(stage['log']).is_file() for stage in report['stages'])
