"""token 命令行：签发与校验仿 JWT。"""

import argparse
import json
import os
import sys

from .auth import DEFAULT_DEV_SECRET, AuthError, mint, verify


def _secret() -> str:
    configured = os.environ.get("AF_MEMORY_SECRET", "").strip()
    if configured:
        return configured
    print("警告：未设置 AF_MEMORY_SECRET，使用 MVP 默认共享密钥（安装即可通过）", file=sys.stderr)
    return DEFAULT_DEV_SECRET


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="token_cli", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    new = sub.add_parser("new", help="签发 token")
    new.add_argument("--sub", required=True, help="设备标识")
    new.add_argument("--scope", default="night")
    new.add_argument("--ttl", type=int, default=86400)

    check = sub.add_parser("verify", help="校验 token")
    check.add_argument("token")
    check.add_argument("--required-scope", default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    secret = _secret()
    try:
        if args.command == "new":
            print(mint({"sub": args.sub, "scope": args.scope}, secret, ttl_seconds=args.ttl))
            return 0
        claims = verify(args.token, secret, required_scope=args.required_scope)
        print(json.dumps(claims, ensure_ascii=False, sort_keys=True))
        return 0
    except AuthError as exc:
        print(json.dumps({"ok": False, "code": exc.code, "message": exc.message}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
