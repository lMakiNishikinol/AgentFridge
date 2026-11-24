"""热更新逻辑的离线测试：版本比较、摘要校验、原子替换与回滚。"""

import hashlib
import io
import sys
import tarfile
import urllib.request
from pathlib import Path

import pytest

# Termux 包不是 fridge_agents 的子包，按手机上真实用法从包目录导入。
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy" / "termux"))

from night_local.update import (  # noqa: E402
    UpdateError,
    apply,
    choose_update,
    download_verified,
    installed_version,
    rollback,
    run,
)
from night_local import update as update_module  # noqa: E402


def _make_bundle(path: Path, files: dict[str, str]) -> Path:
    with tarfile.open(path, "w:gz") as archive:
        for name, content in files.items():
            data = content.encode("utf-8")
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return path


def test_choose_update_matrix():
    assert choose_update(None, {"version": "2026.11.23.1"}) is True
    assert choose_update("2026.11.22.1", {"version": "2026.11.23.1"}) is True
    assert choose_update("2026.11.23.1", {"version": "2026.11.23.1"}) is False
    assert choose_update("2026.11.24.1", {"version": "2026.11.23.1"}) is False


def test_choose_update_requires_version():
    with pytest.raises(UpdateError) as excinfo:
        choose_update(None, {"url": "x"})

    assert excinfo.value.code == "MANIFEST_INVALID"


def test_download_verified_detects_hash_mismatch(tmp_path, monkeypatch):
    monkeypatch.setattr(update_module, "_open_https", urllib.request.urlopen)
    source = _make_bundle(tmp_path / "src.tar.gz", {"a.txt": "hello"})
    target = tmp_path / "out" / "bundle.tar.gz"

    with pytest.raises(UpdateError) as excinfo:
        download_verified(source.as_uri(), "0" * 64, target)

    assert excinfo.value.code == "UPDATE_HASH_MISMATCH"
    assert not target.exists()


def test_download_verified_accepts_matching_hash(tmp_path, monkeypatch):
    monkeypatch.setattr(update_module, "_open_https", urllib.request.urlopen)
    source = _make_bundle(tmp_path / "src.tar.gz", {"a.txt": "hello"})
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    target = tmp_path / "out" / "bundle.tar.gz"

    download_verified(source.as_uri(), digest, target)

    assert target.read_bytes() == source.read_bytes()


def test_apply_swaps_atomically_and_keeps_previous(tmp_path):
    target = tmp_path / "app"
    target.mkdir()
    (target / "old.txt").write_text("old", encoding="utf-8")
    bundle = _make_bundle(tmp_path / "new.tar.gz", {"new.txt": "new"})

    apply(bundle, target)

    assert (target / "new.txt").read_text(encoding="utf-8") == "new"
    assert not (target / "old.txt").exists()
    assert (tmp_path / "app.prev" / "old.txt").read_text(encoding="utf-8") == "old"


def test_rollback_restores_previous(tmp_path):
    target = tmp_path / "app"
    target.mkdir()
    (target / "old.txt").write_text("old", encoding="utf-8")
    bundle = _make_bundle(tmp_path / "new.tar.gz", {"new.txt": "new"})
    apply(bundle, target)

    rollback(target)

    assert (target / "old.txt").read_text(encoding="utf-8") == "old"
    assert not (target / "new.txt").exists()


def test_rollback_without_previous_fails(tmp_path):
    with pytest.raises(UpdateError) as excinfo:
        rollback(tmp_path / "app")

    assert excinfo.value.code == "ROLLBACK_UNAVAILABLE"


def test_apply_rejects_path_traversal(tmp_path):
    bundle = tmp_path / "evil.tar.gz"
    with tarfile.open(bundle, "w:gz") as archive:
        data = b"x"
        info = tarfile.TarInfo("../escape.txt")
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))

    with pytest.raises(UpdateError) as excinfo:
        apply(bundle, tmp_path / "app")

    assert excinfo.value.code == "UPDATE_UNSAFE_ARCHIVE"


def test_run_updates_and_records_version(tmp_path, monkeypatch):
    monkeypatch.setattr(update_module, "_open_https", urllib.request.urlopen)
    bundle = _make_bundle(tmp_path / "b.tar.gz", {"pkg/x.py": "print(1)"})
    digest = hashlib.sha256(bundle.read_bytes()).hexdigest()
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        '{"version":"2026.11.23.1","url":"%s","sha256":"%s"}' % (bundle.as_uri(), digest),
        encoding="utf-8",
    )
    target = tmp_path / "app"
    target.mkdir()

    result = run(manifest_url=manifest.as_uri(), target_dir=target)

    assert result["action"] == "updated"
    assert installed_version(target) == "2026.11.23.1"
    assert (target / "pkg" / "x.py").is_file()


def test_run_reports_up_to_date(tmp_path, monkeypatch):
    monkeypatch.setattr(update_module, "_open_https", urllib.request.urlopen)
    bundle = _make_bundle(tmp_path / "b.tar.gz", {"pkg/x.py": "1"})
    digest = hashlib.sha256(bundle.read_bytes()).hexdigest()
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        '{"version":"2026.11.23.1","url":"%s","sha256":"%s"}' % (bundle.as_uri(), digest),
        encoding="utf-8",
    )
    target = tmp_path / "app"
    target.mkdir()
    (target / ".version").write_text("2026.11.23.1\n", encoding="utf-8")

    assert run(manifest_url=manifest.as_uri(), target_dir=target)["action"] == "up_to_date"


def test_run_check_only_does_not_install(tmp_path, monkeypatch):
    monkeypatch.setattr(update_module, "_open_https", urllib.request.urlopen)
    bundle = _make_bundle(tmp_path / "b.tar.gz", {"pkg/x.py": "1"})
    digest = hashlib.sha256(bundle.read_bytes()).hexdigest()
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        '{"version":"2026.11.23.1","url":"%s","sha256":"%s"}' % (bundle.as_uri(), digest),
        encoding="utf-8",
    )
    target = tmp_path / "app"
    target.mkdir()

    result = run(manifest_url=manifest.as_uri(), target_dir=target, check_only=True)

    assert result["action"] == "update_available"
    assert not (target / "pkg").exists()


@pytest.mark.parametrize("url", [
    "http://example.com/manifest.json", "file:///tmp/manifest.json",
    "https://user:password@example.com/file", "https://example.com/file#fragment",
])
def test_update_rejects_insecure_urls_before_opening(url):
    with pytest.raises(UpdateError) as error:
        update_module._open_https(url)
    assert error.value.code == "UPDATE_URL_INVALID"


def test_update_rejects_redirect():
    with pytest.raises(UpdateError) as error:
        update_module._NoRedirect().redirect_request(None, None, 302, "redirect", {}, "http://evil")
    assert error.value.code == "UPDATE_REDIRECT_REJECTED"
