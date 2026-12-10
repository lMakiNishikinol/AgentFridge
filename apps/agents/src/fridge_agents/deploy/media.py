"""OBS 图片下载：只允许 https + 域名白名单，下载后校验摘要，不匹配即拒绝。"""

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

import httpx

from fridge_agents.errors import AgentFailure

DIGEST = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True)
class MediaPolicy:
    directory: Path
    allowed_hosts: tuple[str, ...]
    max_bytes: int = 5 * 1024 * 1024
    timeout: float = 30.0
    # 云上运行时要取本机 nginx 暴露的裁剪图，demo 部署没有 TLS；摘要仍逐字节校验。
    allow_http: bool = False
    # 下载时附带的固定请求头（例如服务令牌），不进入日志。
    headers: tuple[tuple[str, str], ...] = ()


def checked_host(url: str, allowed: tuple[str, ...], *, allow_http: bool = False) -> str:
    """拒绝不允许的协议、含凭据或不在白名单的地址，避免把签名 URL 送到任意主机。"""
    try:
        parsed = httpx.URL(url)
    except (httpx.InvalidURL, TypeError) as exc:
        raise AgentFailure("MEDIA_REF_INVALID", "媒体地址无效") from exc
    allowed_schemes = ("https", "http") if allow_http else ("https",)
    if parsed.scheme not in allowed_schemes or not parsed.host or parsed.userinfo:
        raise AgentFailure("MEDIA_REF_INVALID", "媒体地址协议或凭据不受支持")
    host = parsed.host.lower()
    if not any(host == item or host.endswith("." + item) for item in allowed if item):
        raise AgentFailure("MEDIA_HOST_DENIED", "媒体域名不在白名单内")
    return host


class MediaFetcher:
    """把受控图片引用解析成工作区内文件；同一摘要重复取用是幂等的。"""

    def __init__(self, policy: MediaPolicy, *, client: httpx.Client | None = None):
        self.policy = policy
        self._client = client
        policy.directory.mkdir(parents=True, exist_ok=True)

    def fetch(self, media_ref: str, url: str, digest: str) -> Path:
        digest = str(digest).lower()
        if not DIGEST.match(digest):
            raise AgentFailure("MEDIA_REF_INVALID", "媒体摘要必须是 64 位小写十六进制")
        target = self.policy.directory / f"{digest}.jpg"
        if target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == digest:
            return target
        checked_host(url, self.policy.allowed_hosts, allow_http=self.policy.allow_http)
        data = self._download(url)
        if hashlib.sha256(data).hexdigest() != digest:
            raise AgentFailure("MEDIA_DIGEST_MISMATCH", f"媒体 {media_ref} 内容与声明摘要不符")
        temporary = target.with_suffix(".part")
        temporary.write_bytes(data)
        temporary.replace(target)
        return target

    @staticmethod
    def release(path: Path) -> None:
        """识别完成后删除本地副本；失败不影响本轮结果。"""
        try:
            Path(path).unlink(missing_ok=True)
        except OSError:
            pass

    def _download(self, url: str) -> bytes:
        client = self._client or httpx.Client(follow_redirects=False)
        try:
            with client.stream(
                "GET", url, timeout=self.policy.timeout, headers=dict(self.policy.headers)
            ) as response:
                if response.status_code >= 400:
                    raise AgentFailure(
                        "MEDIA_FETCH_FAILED", f"媒体下载返回 HTTP {response.status_code}"
                    )
                declared = response.headers.get("content-length", "")
                if declared.isdigit() and int(declared) > self.policy.max_bytes:
                    raise AgentFailure("MEDIA_TOO_LARGE", "媒体超过大小上限")
                chunks, total = [], 0
                for chunk in response.iter_bytes():
                    total += len(chunk)
                    if total > self.policy.max_bytes:
                        raise AgentFailure("MEDIA_TOO_LARGE", "媒体超过大小上限")
                    chunks.append(chunk)
                return b"".join(chunks)
        except AgentFailure:
            raise
        except httpx.HTTPError as exc:
            raise AgentFailure("MEDIA_FETCH_FAILED", "媒体下载失败") from exc
        finally:
            if self._client is None:
                client.close()
