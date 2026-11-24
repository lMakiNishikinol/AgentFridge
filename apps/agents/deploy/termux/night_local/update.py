"""Termux 侧自动热更新：读 manifest、比对版本、校验摘要、原子替换、可回滚。"""

import argparse
import hashlib
import json
import shutil
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

MANIFEST_TIMEOUT = 20
CHUNK = 65536


class UpdateError(Exception):
    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code
        self.message = message or code


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise UpdateError("UPDATE_REDIRECT_REJECTED", "更新请求不允许重定向")


def _open_https(url: str):
    try:
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
            raise ValueError("invalid HTTPS URL")
    except (TypeError, ValueError) as exc:
        raise UpdateError("UPDATE_URL_INVALID", "更新地址必须为无凭据的 HTTPS URL") from exc
    return urllib.request.build_opener(_NoRedirect()).open(url, timeout=MANIFEST_TIMEOUT)


def _version_tuple(value: str) -> tuple:
    parts = []
    for chunk in str(value).strip().split("."):
        digits = "".join(ch for ch in chunk if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def choose_update(local_version: str | None, manifest: dict) -> bool:
    """本地为空或严格更旧才更新；相同或更新都不动。"""
    remote = manifest.get("version")
    if not isinstance(remote, str) or not remote.strip():
        raise UpdateError("MANIFEST_INVALID", "manifest 缺少 version")
    if not local_version:
        return True
    return _version_tuple(remote) > _version_tuple(local_version)


def read_manifest(url: str) -> dict:
    try:
        with _open_https(url) as response:
            data = json.loads(response.read().decode("utf-8"))
    except UpdateError:
        raise
    except Exception as exc:  # noqa: BLE001 - 更新失败必须给出稳定错误码
        raise UpdateError("MANIFEST_UNAVAILABLE", f"读取 manifest 失败：{type(exc).__name__}") from exc
    if not isinstance(data, dict) or not data.get("url") or not data.get("sha256"):
        raise UpdateError("MANIFEST_INVALID", "manifest 缺少 url 或 sha256")
    return data


def download_verified(url: str, sha256: str, dest: Path) -> Path:
    expected = str(sha256).lower()
    digest = hashlib.sha256()
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        with _open_https(url) as response:
            with dest.open("wb") as handle:
                while True:
                    chunk = response.read(CHUNK)
                    if not chunk:
                        break
                    digest.update(chunk)
                    handle.write(chunk)
    except UpdateError:
        dest.unlink(missing_ok=True)
        raise
    except Exception as exc:  # noqa: BLE001
        dest.unlink(missing_ok=True)
        raise UpdateError("DOWNLOAD_FAILED", f"下载失败：{type(exc).__name__}") from exc
    if digest.hexdigest() != expected:
        dest.unlink(missing_ok=True)
        raise UpdateError("UPDATE_HASH_MISMATCH", "摘要与 manifest 不符，已丢弃")
    return dest


def apply(bundle: Path, target_dir: Path) -> Path:
    """解包到 <target>.new，成功后原子替换，旧目录保留为 <target>.prev。"""
    target_dir = target_dir.resolve()
    staging = target_dir.with_name(target_dir.name + ".new")
    previous = target_dir.with_name(target_dir.name + ".prev")
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True, exist_ok=True)
    try:
        with tarfile.open(bundle, "r:gz") as archive:
            for member in archive.getmembers():
                name = member.name.replace("\\", "/")
                if name.startswith("/") or ".." in name.split("/"):
                    raise UpdateError("UPDATE_UNSAFE_ARCHIVE", "包内路径越界")
            archive.extractall(staging, filter="data")
    except UpdateError:
        raise
    except (tarfile.TarError, OSError) as exc:
        raise UpdateError("UPDATE_EXTRACT_FAILED", f"解包失败：{type(exc).__name__}") from exc
    if previous.exists():
        shutil.rmtree(previous, ignore_errors=True)
    if target_dir.exists():
        target_dir.rename(previous)
    staging.rename(target_dir)
    return target_dir


def rollback(target_dir: Path) -> Path:
    target_dir = target_dir.resolve()
    previous = target_dir.with_name(target_dir.name + ".prev")
    if not previous.exists():
        raise UpdateError("ROLLBACK_UNAVAILABLE", "没有可回滚的上一版本")
    broken = target_dir.with_name(target_dir.name + ".broken")
    shutil.rmtree(broken, ignore_errors=True)
    if target_dir.exists():
        target_dir.rename(broken)
    previous.rename(target_dir)
    return target_dir


def installed_version(target_dir: Path) -> str | None:
    path = target_dir / ".version"
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8").strip()
    return text or None


def run(
    *,
    manifest_url: str,
    target_dir: Path,
    check_only: bool = False,
    rollback_previous: bool = False,
) -> dict:
    if rollback_previous:
        rollback(target_dir)
        return {"action": "rollback", "dir": str(target_dir)}
    local = installed_version(target_dir)
    manifest = read_manifest(manifest_url)
    if not choose_update(local, manifest):
        return {"action": "up_to_date", "local": local, "remote": manifest["version"]}
    if check_only:
        return {"action": "update_available", "local": local, "remote": manifest["version"]}
    with tempfile.TemporaryDirectory() as tmp:
        bundle = download_verified(manifest["url"], manifest["sha256"], Path(tmp) / "bundle.tar.gz")
        apply(bundle, target_dir)
    (target_dir / ".version").write_text(str(manifest["version"]).strip() + "\n", encoding="utf-8")
    return {"action": "updated", "from": local, "to": manifest["version"]}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="night_local.update", description=__doc__)
    parser.add_argument("--manifest-url", default=None)
    parser.add_argument("--dir", default=None)
    parser.add_argument("--check-only", action="store_true")
    parser.add_argument("--rollback", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    import os

    args = build_parser().parse_args(argv)
    manifest_url = args.manifest_url or os.environ.get("AF_MANIFEST_URL", "").strip()
    target = args.dir or os.environ.get("AF_TERMUX_DIR", "").strip()
    if not manifest_url or not target:
        print(json.dumps({"ok": False, "code": "CONFIG_MISSING", "message": "缺少 manifest 地址或安装目录"}))
        return 2
    try:
        result = run(
            manifest_url=manifest_url,
            target_dir=Path(target),
            check_only=args.check_only,
            rollback_previous=args.rollback,
        )
    except UpdateError as exc:
        print(json.dumps({"ok": False, "code": exc.code, "message": exc.message}, ensure_ascii=False))
        return 3
    print(json.dumps({"ok": True, **result}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
