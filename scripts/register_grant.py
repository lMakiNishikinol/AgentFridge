#!/usr/bin/env python3
"""注册一个 relay grant 并用该 grant 真打一次 MCP 调用（可重跑）。

令牌只从环境变量读，不落命令行、不落文件、不进日志：
  AF_COORDINATOR_TOKEN   coordinator 令牌（注册 grant 用，≥32 字符）
  AF_GRANT_TOKEN         grant 令牌（调用 MCP 用，≥32 字符）

可选环境变量：
  AF_GRANT_API_URL       grant 注册地址，默认 http://127.0.0.1:8010/bridge/v1/grants
                         （coordinator 接口只在回环暴露，不经 nginx）
  AF_MCP_URL             MCP 端点，默认 http://127.0.0.1/mcp（宿主 nginx 80 已代理到 relay:8010）
  AF_GRANT_TTL_SECONDS   默认 300，不得超过 relay 的 AF_RELAY_GRANT_TTL_MAX_SECONDS
  AF_GRANT_ROLE          默认 planner（fridge_context 在 planner/reviewer/night 三种角色内）
  AF_GRANT_TOOLS         逗号分隔的允许工具；默认取 AF_MCP_TOOL 或 fridge_context
  AF_MCP_TOOL            单个工具名（兼容旧用法）
  AF_GRANT_KINDS         逗号分隔的 allowed_kinds（meal,health）
  AF_GRANT_ANY_REF       1/true 时允许本轮新产生的 result_ref（服务 grant）
  AF_GRANT_REQUEST_ID / AF_GRANT_TASK_ID / AF_GRANT_INVOCATION_ID / AF_GRANT_CONTEXT_ID
                         默认按本次运行随机生成；backend 的 T01 只把 context_id 原样回显

脚本只用标准库，不依赖仓库里的包，方便在服务器上直接 python3 运行。
退出码 0 表示 grant 注册、tools/list、tools/call 全部成功且业务结果 ok=true。
"""

import json
import os
import sys
import urllib.error
import urllib.request
import uuid
from datetime import UTC, datetime, timedelta
from hashlib import sha256

GRANT_API_URL = os.environ.get("AF_GRANT_API_URL", "http://127.0.0.1:8010/bridge/v1/grants")
MCP_URL = os.environ.get("AF_MCP_URL", "http://127.0.0.1/mcp")
COORDINATOR_TOKEN = os.environ.get("AF_COORDINATOR_TOKEN", "")
GRANT_TOKEN = os.environ.get("AF_GRANT_TOKEN", "")
TTL_SECONDS = int(os.environ.get("AF_GRANT_TTL_SECONDS", "300"))
ROLE = os.environ.get("AF_GRANT_ROLE", "planner")
TOOL = os.environ.get("AF_MCP_TOOL", "fridge_context")
TOOLS = [
    item.strip()
    for item in (os.environ.get("AF_GRANT_TOOLS") or TOOL).split(",")
    if item.strip()
]
KINDS = [
    item.strip()
    for item in (os.environ.get("AF_GRANT_KINDS") or "").split(",")
    if item.strip()
]
ANY_REF = (os.environ.get("AF_GRANT_ANY_REF") or "").lower() in {"1", "true", "yes", "on"}


def fail(message: str) -> None:
    print(f"失败：{message}", file=sys.stderr)
    raise SystemExit(1)


def post(url: str, body: dict, token: str) -> tuple[int, dict]:
    request = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode(),
        headers={
            "content-type": "application/json",
            # MCP streamable HTTP 要求客户端同时接受 JSON 与 SSE
            "accept": "application/json, text/event-stream",
            "authorization": f"Bearer {token}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read() or b"{}"
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, {"raw": raw.decode(errors="replace")}


def rpc(token: str, request_id: int, method: str, params: dict) -> dict:
    body = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
    status, response = post(MCP_URL, body, token)
    if status != 200 or "error" in response:
        fail(f"MCP {method} HTTP {status}：{json.dumps(response, ensure_ascii=False)}")
    return response["result"]


def identifier(prefix: str) -> str:
    return prefix + uuid.uuid4().hex


def main() -> int:
    if len(COORDINATOR_TOKEN) < 32 or len(GRANT_TOKEN) < 32:
        fail("需要 AF_COORDINATOR_TOKEN 与 AF_GRANT_TOKEN（各 ≥32 字符）")

    grant_id = identifier("grant_")
    expires_at = datetime.now(UTC) + timedelta(seconds=TTL_SECONDS)
    registration = {
        "grant_id": grant_id,
        "request_id": os.environ.get("AF_GRANT_REQUEST_ID") or identifier("req_"),
        "task_id": os.environ.get("AF_GRANT_TASK_ID") or identifier("task_"),
        "invocation_id": os.environ.get("AF_GRANT_INVOCATION_ID") or identifier("invk_"),
        "context_id": os.environ.get("AF_GRANT_CONTEXT_ID") or identifier("ctx_"),
        "role": ROLE,
        "allowed_tools": TOOLS,
        "allowed_kinds": KINDS,
        "allow_any_result_ref": ANY_REF,
        "token_sha256": sha256(GRANT_TOKEN.encode()).hexdigest(),
        "expires_at": expires_at.isoformat(),
    }

    status, body = post(GRANT_API_URL, registration, COORDINATOR_TOKEN)
    code = (body.get("error") or {}).get("code")
    if status == 409 and code == "CREDENTIAL_REUSED":
        # 同一令牌只能绑定一个 grant：重跑时沿用已注册的那个，直接探测 MCP
        print("该 grant 令牌已注册过 grant，跳过注册直接探测 MCP")
    elif status != 200 or not body.get("ok"):
        fail(f"注册 grant HTTP {status}：{json.dumps(body, ensure_ascii=False)}")
    else:
        print(f"grant 已注册 grant_id={grant_id} expires_at={expires_at.isoformat()}")

    listed = rpc(GRANT_TOKEN, 1, "tools/list", {})
    names = [tool["name"] for tool in listed.get("tools", [])]
    print(f"tools/list -> {names}")

    execution_id = identifier("exec_")
    result = rpc(
        GRANT_TOKEN,
        2,
        "tools/call",
        {"name": TOOLS[0], "arguments": {"execution_id": execution_id, "business": {}}},
    )
    payload = result.get("structuredContent") or {}
    print(f"tools/call {TOOLS[0]} execution_id={execution_id}")
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    if result.get("isError"):
        fail(f"{TOOLS[0]} 返回业务失败")
    return 0


if __name__ == "__main__":
    sys.exit(main())
