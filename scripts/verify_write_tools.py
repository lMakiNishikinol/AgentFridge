#!/usr/bin/env python3
"""验证写工具：T02 建提案 → T03 读回 → T04 确定性校验 → T05 独立复核。

grant 按调用用途签发：`fridge_proposal_get/validate/review_record` 只接受 `result_refs`
内的引用，而引用要等 T02 建出来才知道，因此按用途分三次注册：

  1. grant A（planner）：fridge_context + fridge_proposal_create，allowed_kinds=["meal"]
  2. T02 建提案（只用库存里真实存在的食材），拿 result_ref / payload_hash / version
  3. grant B（planner）：fridge_proposal_get + fridge_proposal_validate，绑定该引用
  4. grant C（reviewer）：fridge_review_record，绑定该引用 → 复核后 state=reviewed

令牌只从环境变量读：AF_COORDINATOR_TOKEN、AF_TOKEN_A、AF_TOKEN_B、AF_TOKEN_C（各 ≥32 字符）。
coordinator 接口只在回环暴露，因此只在服务器本机执行。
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
COORDINATOR = os.environ.get("AF_COORDINATOR_TOKEN", "")
TOKEN_A = os.environ.get("AF_TOKEN_A", "")
TOKEN_B = os.environ.get("AF_TOKEN_B", "")
TOKEN_C = os.environ.get("AF_TOKEN_C", "")
TTL = int(os.environ.get("AF_GRANT_TTL_SECONDS", "3600"))
HOUSEHOLD = os.environ.get("AF_CONNECTOR_HOUSEHOLD_ID", "")


def fail(message: str) -> None:
    print(f"失败：{message}", file=sys.stderr)
    raise SystemExit(1)


def post(url: str, body: dict, token: str) -> tuple[int, dict]:
    request = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode(),
        headers={
            "content-type": "application/json",
            "accept": "application/json, text/event-stream",
            "authorization": f"Bearer {token}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read() or b"{}"
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, {"raw": raw.decode(errors="replace")}


def rpc(token: str, request_id: int, method: str, params: dict) -> dict:
    status, response = post(
        MCP_URL, {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}, token
    )
    if status != 200 or "error" in response:
        fail(f"MCP {method} HTTP {status}：{json.dumps(response, ensure_ascii=False)}")
    return response["result"]


def register(token: str, *, role: str, tools: list[str], kinds: list[str], refs: list[str]) -> None:
    body = {
        "grant_id": "grant_" + uuid.uuid4().hex,
        "request_id": os.environ.get("AF_GRANT_REQUEST_ID") or "req_" + uuid.uuid4().hex,
        "task_id": os.environ.get("AF_GRANT_TASK_ID") or "task_" + uuid.uuid4().hex,
        "invocation_id": "invk_" + uuid.uuid4().hex,
        "context_id": os.environ.get("AF_GRANT_CONTEXT_ID") or "ctx_" + uuid.uuid4().hex,
        "role": role,
        "allowed_tools": tools,
        "allowed_kinds": kinds,
        "result_refs": refs,
        "token_sha256": sha256(token.encode()).hexdigest(),
        "expires_at": (datetime.now(UTC) + timedelta(seconds=TTL)).isoformat(),
    }
    status, response = post(GRANT_API_URL, body, COORDINATOR)
    code = (response.get("error") or {}).get("code")
    if status == 409 and code == "CREDENTIAL_REUSED":
        print("令牌已注册过 grant，沿用")
        return
    if status != 200 or not response.get("ok"):
        fail(f"注册 grant HTTP {status}：{json.dumps(response, ensure_ascii=False)}")


def call(token: str, request_id: int, tool: str, *, business: dict,
         operation_id: str | None = None) -> dict:
    arguments = {"execution_id": "exec_" + uuid.uuid4().hex, "business": business}
    if operation_id is not None:
        arguments["operation_id"] = operation_id
    result = rpc(token, request_id, "tools/call", {"name": tool, "arguments": arguments})
    payload = result.get("structuredContent") or {}
    if result.get("isError") or not payload.get("ok"):
        fail(f"{tool} 业务失败：{json.dumps(payload, ensure_ascii=False)[:600]}")
    return payload["data"]


def meal_proposal() -> dict:
    """只用库里真实存在的食材：T04 才会 hard_ok=True，T05 才允许进入独立复核。"""
    return {
        "kind": "meal",
        "payload": {
            "options": [
                {
                    "option_id": "opt_1",
                    "mode": "new",
                    "title": "番茄牛奶蒸蛋",
                    "ingredients": [
                        {"name": "番茄", "quantity": "0.5", "unit": "kg"},
                        {"name": "牛奶", "quantity": "1", "unit": "盒"},
                        {"name": "米饭", "quantity": "1", "unit": "盒"},
                    ],
                    "steps": ["番茄切块", "牛奶与蛋液调匀", "上锅蒸熟配米饭"],
                    "additional_ingredients": [],
                    "source_refs": [],
                }
            ],
            "recommended_option_id": "opt_1",
            "missing_fields": [],
        },
        "sources": [],
        "expected_versions": {"inventory_version": 1, "profile_version": 0},
    }


def main() -> int:
    for name, value in (
        ("AF_COORDINATOR_TOKEN", COORDINATOR),
        ("AF_TOKEN_A", TOKEN_A),
        ("AF_TOKEN_B", TOKEN_B),
        ("AF_TOKEN_C", TOKEN_C),
    ):
        if len(value) < 32:
            fail(f"{name} 缺失或不足 32 字符")
    if not HOUSEHOLD:
        fail("需要 AF_CONNECTOR_HOUSEHOLD_ID")

    print("== 注册 grant A（planner：context + create） ==")
    register(TOKEN_A, role="planner",
             tools=["fridge_context", "fridge_proposal_create"], kinds=["meal"], refs=[])
    listed = [tool["name"] for tool in rpc(TOKEN_A, 1, "tools/list", {}).get("tools", [])]
    print("tools/list ->", listed)

    print("== T02 建提案 ==")
    execution_id = "exec_" + uuid.uuid4().hex
    operation_id = "op_" + uuid.uuid4().hex
    arguments = {"execution_id": execution_id, "operation_id": operation_id,
                 "business": meal_proposal()}
    created = rpc(TOKEN_A, 2, "tools/call",
                  {"name": "fridge_proposal_create", "arguments": arguments})
    payload = created.get("structuredContent") or {}
    if created.get("isError") or not payload.get("ok"):
        fail(f"T02 失败：{json.dumps(payload, ensure_ascii=False)[:600]}")
    data = payload["data"]
    print(json.dumps(data, ensure_ascii=False))
    result_ref = data["result_ref"]

    print("== T02 幂等重放（同 execution_id + operation_id） ==")
    replay = rpc(TOKEN_A, 3, "tools/call",
                 {"name": "fridge_proposal_create", "arguments": arguments})
    replay_data = (replay.get("structuredContent") or {}).get("data") or {}
    if replay_data.get("result_ref") != result_ref or replay_data.get("payload_hash") != data["payload_hash"]:
        fail("重放没有返回同一份提案")
    print("重放一致 result_ref =", result_ref)

    print("== 注册 grant B（planner：get + validate，绑定该引用） ==")
    register(TOKEN_B, role="planner",
             tools=["fridge_proposal_get", "fridge_proposal_validate"], kinds=[], refs=[result_ref])
    fetched = call(TOKEN_B, 4, "fridge_proposal_get", business={"result_ref": result_ref})
    print("T03 state =", fetched.get("state"), "version =", fetched.get("proposal_version"))

    binding = {
        "result_ref": result_ref,
        "expected_proposal_version": fetched["proposal_version"],
        "payload_hash": fetched["payload_hash"],
    }
    validated = call(TOKEN_B, 5, "fridge_proposal_validate", business=binding)
    print("T04 ->", json.dumps(validated, ensure_ascii=False))
    if not validated.get("hard_ok"):
        fail(f"确定性校验未通过：{json.dumps(validated.get('issues'), ensure_ascii=False)}")

    print("== 注册 grant C（reviewer：T05 独立复核） ==")
    register(TOKEN_C, role="reviewer",
             tools=["fridge_review_record"], kinds=[], refs=[result_ref])
    reviewed = call(TOKEN_C, 6, "fridge_review_record", operation_id="op_" + uuid.uuid4().hex,
                    business={**binding, "semantic_ok": True, "issues": []})
    print("T05 ->", json.dumps(reviewed, ensure_ascii=False))

    final = call(TOKEN_B, 7, "fridge_proposal_get", business={"result_ref": result_ref})
    print("最终 state =", final.get("state"), "review_status =", final.get("review_status"))
    if final.get("state") != "reviewed":
        fail(f"复核后状态应为 reviewed，实际 {final.get('state')}")
    print("PROPOSAL", result_ref)
    return 0


if __name__ == "__main__":
    sys.exit(main())
