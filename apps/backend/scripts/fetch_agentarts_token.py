"""联调脚本：验证 IAM 取 token 与 AgentArts invocations 这一跳。

真实凭据和真实网络调用只发生在此脚本，单测不执行它。
必需环境变量：
  HUAWEICLOUD_SDK_AK / HUAWEICLOUD_SDK_SK  IAM 永久凭据
  AF_AGENTARTS_REGION                     例如 cn-north-4
  AF_AGENTARTS_ENDPOINT                   AgentArts 运行时基地址（不带结尾斜杠）
可选环境变量：
  AF_AGENTARTS_AGENT                      默认 agentfridge
  AF_AGENTARTS_TIMEOUT                    默认 120 秒

用法：
  uv run --locked python -m scripts.fetch_agentarts_token
  uv run --locked python -m scripts.fetch_agentarts_token --entry R02 --input payload.json

省略 --input 时只验证 IAM 令牌；给了 --input 就把该 JSON 作为 input 字段发一次调用。
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path

import httpx

from app.core.config import Settings
from app.core.errors import AppError
from app.integration.agentarts_runtime import AgentArtsCloudRuntime


async def _probe(entry: str, payload_path: Path | None) -> int:
    # 脚本不碰数据库，只借 Settings 读取 AF_AGENTARTS_*；其余必填项给占位值。
    settings = Settings(
        agentarts_enabled=True,
        database_url="postgresql+psycopg://unused:unused@127.0.0.1:1/unused",
    )
    async with httpx.AsyncClient(follow_redirects=False) as client:
        runtime = AgentArtsCloudRuntime(settings, client=client)
        try:
            if payload_path is None:
                token = await runtime.bearer_token()
                print(f"IAM 令牌获取成功：长度 {len(token)}，前缀 {token[:6]}…")
                return 0
            payload = json.loads(payload_path.read_text(encoding="utf-8"))
            response = await runtime.invoke(entry, payload)
            print(json.dumps(response, ensure_ascii=False, indent=2))
            return 0
        except AppError as error:
            print(f"失败：{error.status} {error.code} {error.message}", file=sys.stderr)
            if error.details:
                print(json.dumps(error.details, ensure_ascii=False), file=sys.stderr)
            return 1
        finally:
            await runtime.aclose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--entry", default="R02", choices=["R01", "R02", "review", "night"])
    parser.add_argument("--input", type=Path, help="input 字段的 JSON 文件；省略则只验证令牌")
    args = parser.parse_args()
    if args.input is not None and not args.input.is_file():
        parser.error(f"--input 指向的文件不存在：{args.input}")
    try:
        code = asyncio.run(_probe(args.entry, args.input))
    except ValueError as error:
        # Settings 校验失败或 input 文件不是合法 JSON。
        print(f"配置或输入不完整：{error}", file=sys.stderr)
        raise SystemExit(1) from error
    raise SystemExit(code)


if __name__ == "__main__":
    main()
