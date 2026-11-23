#!/usr/bin/env python3
"""Termux 鉴权校验服务（标准库实现，无第三方依赖）。

    POST /app/v1/auth/verify  {"token": "..."}
    GET  /healthz
"""

import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from auth import DEFAULT_DEV_SECRET, AuthError, verify  # noqa: E402

MAX_BODY = 8 * 1024


def _secret() -> str:
    configured = os.environ.get("AF_MEMORY_SECRET", "").strip()
    if configured:
        return configured
    print("[authd] 警告：未设置 AF_MEMORY_SECRET，使用 MVP 默认共享密钥", flush=True)
    return DEFAULT_DEV_SECRET


class Handler(BaseHTTPRequestHandler):
    server_version = "agentfridge-authd"

    def _respond(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 - 标准库接口
        if self.path == "/healthz":
            self._respond(200, {"status": "ok"})
        else:
            self._respond(404, {"ok": False, "code": "NOT_FOUND"})

    def do_POST(self) -> None:  # noqa: N802 - 标准库接口
        if self.path != "/app/v1/auth/verify":
            self._respond(404, {"ok": False, "code": "NOT_FOUND"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY:
            self._respond(413, {"ok": False, "code": "BODY_INVALID"})
            return
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            token = payload.get("token") if isinstance(payload, dict) else None
        except (ValueError, UnicodeDecodeError):
            self._respond(400, {"ok": False, "code": "BODY_INVALID"})
            return
        try:
            claims = verify(token, _secret(), required_scope=None)
        except AuthError as exc:
            # 不打印 token 原文
            self._respond(401, {"ok": False, "code": exc.code})
            return
        print(f"[authd] verified sub={claims.get('sub')}", flush=True)
        self._respond(200, {"ok": True, "sub": claims.get("sub"), "scope": claims.get("scope"), "exp": claims.get("exp")})

    def log_message(self, fmt: str, *args) -> None:  # noqa: A003
        print("[authd] " + fmt % args, flush=True)


def main() -> int:
    host = os.environ.get("AF_AUTHD_HOST", "127.0.0.1")
    port = int(os.environ.get("AF_AUTHD_PORT", "8093"))
    server = ThreadingHTTPServer((host, port), Handler)
    print(f"[authd] listening on {host}:{port}", flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
