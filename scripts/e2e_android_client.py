#!/usr/bin/env python3
"""模拟安卓客户端跑一遍真实链路。

只打真实 HTTP：登录 → 库存 → 普通查询（query 路由）→ 一顿饭（meal 路由，经
MCP 取 T01 上下文与 RAG 检索）→ 同一 Idempotency-Key 重放 → 会话读回。
可选：带 AF_E2E_DEVICE_TOKEN 时再模拟一次相机裁剪图上报（W04）并取回 media_ref。

用法：

    AF_E2E_BASE=http://127.0.0.1:8000 AF_E2E_ORIGIN=http://<SERVER_HOST> \
    AF_E2E_ACCOUNT=demo AF_E2E_PASSWORD=... python scripts/e2e_android_client.py

直连回环时 ORIGIN 必须单独给：写请求的 Origin 要命中后端 allowlist。
"""

import base64
import hashlib
import json
import os
import secrets
import sys

import httpx

BASE = os.environ.get("AF_E2E_BASE", "http://127.0.0.1:8000").rstrip("/")
ORIGIN = os.environ.get("AF_E2E_ORIGIN", BASE).rstrip("/")
ACCOUNT = os.environ.get("AF_E2E_ACCOUNT", "")
PASSWORD = os.environ.get("AF_E2E_PASSWORD", "")
DEVICE_TOKEN = os.environ.get("AF_E2E_DEVICE_TOKEN", "")
TIMEOUT = float(os.environ.get("AF_E2E_TIMEOUT", "180"))

# 64x64 合法 PNG：百炼视觉模型要求最短边 > 10，1x1 会被 400 拒绝。
PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAEAAAABACAYAAACqaXHeAAAAAXNSR0IArs4c6QAAAARnQU1B"
    "AACxjwv8YQUAAAAJcEhZcwAADsMAAA7DAcdvqGQAAAFFSURBVHhe7dCxEcMwDEPRDOb9p8gQ"
    "3iA5F25+I1IiJd4RxWtQiBA+933/Ovsw6EYDMOhGAzDoRgMw6EYDMOhGAzDoRgMwyPK9Lje+"
    "kSF9AH5qBt+MlDYAPxGBNyKkDMDikXhrVegALJuJt2eFDcCCO7DDjJABWGwndvHSAAy8WOgE"
    "dvJYGoBFTmI3Kw3AwIoFKmBHCw3AwIKHK2HXEQ3AwIJHK2HXEQ3AwIJHK2HXEQ3AwIJHK2HX"
    "EQ3AwIJHK2HXEQ3AwIJHK2HXEQ3AwIJHK2HXkakBHjxcATtaaAAGHixwErtZaQAGXixyAjt5"
    "LA/wYKGd2MVLAzCYxWI7sMOMsAEeLJiJt2eFDvBi2Ui8tSplgAeLR+CNCGkDvPiJGXwzUvoA"
    "L37Kgm9k2DZAVRqAQTcagEE3GoBBNxqAQTcagEE37Qf4AzGhuxBw89hxAAAAAElFTkSuQmCC"
)
PNG = base64.b64decode(PNG_B64)
SIDE = 64
DIGEST = hashlib.sha256(PNG).hexdigest()

results: list[dict] = []


def record(name: str, ok: bool, detail):
    results.append({"step": name, "ok": ok, "detail": detail})
    mark = "PASS" if ok else "FAIL"
    print(f"[{mark}] {name}: {json.dumps(detail, ensure_ascii=False)[:600]}")


def envelope(response: httpx.Response):
    body = response.json()
    if not isinstance(body, dict) or "data" not in body:
        raise SystemExit(f"响应不是业务包络：{response.status_code} {response.text[:300]}")
    return body


def main() -> int:
    client = httpx.Client(base_url=BASE, timeout=TIMEOUT, follow_redirects=False)

    health = client.get("/healthz")
    ready = client.get("/readyz")
    record("healthz", health.status_code == 200 and health.json()["data"]["status"] == "alive", health.json()["data"])
    record(
        "readyz",
        ready.status_code == 200 and envelope(ready)["data"]["cloud_runtime"] == "enabled",
        envelope(ready)["data"] if ready.status_code == 200 else ready.text[:300],
    )

    login = client.post(
        "/api/v1/session",
        json={"account": ACCOUNT, "password": PASSWORD},
        headers={"Origin": ORIGIN},
    )
    if login.status_code not in (200, 201):
        record("login", False, {"status": login.status_code, "body": login.text[:300]})
        print(json.dumps(results, ensure_ascii=False, indent=2))
        return 1
    session = envelope(login)["data"]
    csrf = session.get("csrf_token") or session.get("csrf")
    record("login", bool(csrf), {"household_id": session.get("household_id"), "has_csrf": bool(csrf)})
    if not csrf:
        print(json.dumps(results, ensure_ascii=False, indent=2))
        return 1

    headers = {"X-CSRF-Token": csrf, "Origin": ORIGIN}

    inventory = client.get("/api/v1/inventory")
    record(
        "inventory",
        inventory.status_code == 200,
        {"status": inventory.status_code, "items": len(envelope(inventory)["data"].get("items", []))}
        if inventory.status_code == 200
        else inventory.text[:300],
    )

    route_id = secrets.token_hex(4)
    query_key = f"e2e-query-{route_id}"
    query_body = {"text": "冰箱里现在有什么？"}
    first = client.post(
        f"/api/v1/chat/conversations/main/{route_id}/messages",
        json=query_body,
        headers={**headers, "Idempotency-Key": query_key},
    )
    if first.status_code != 200:
        record("chat.query", False, {"status": first.status_code, "body": first.text[:500]})
    else:
        data = envelope(first)["data"]
        reply = data.get("reply") or ""
        record(
            "chat.query",
            bool(reply) and "你想查询冰箱内容" not in reply,
            {
                "state": data.get("state"),
                "reply": reply[:300],
                "missing_fields": data.get("missing_fields"),
                "input_version": data.get("input_version"),
            },
        )

    replay = client.post(
        f"/api/v1/chat/conversations/main/{route_id}/messages",
        json=query_body,
        headers={**headers, "Idempotency-Key": query_key},
    )
    same = replay.status_code == 200 and envelope(replay)["data"] == envelope(first)["data"]
    record("chat.query.replay", same, {"status": replay.status_code, "identical": same})

    meal_route = secrets.token_hex(4)
    meal = client.post(
        f"/api/v1/chat/conversations/main/{meal_route}/messages",
        json={"text": "今晚吃什么，两个人，清淡一点"},
        headers={**headers, "Idempotency-Key": f"e2e-meal-{meal_route}"},
    )
    if meal.status_code != 200:
        record("chat.meal", False, {"status": meal.status_code, "body": meal.text[:500]})
    else:
        data = envelope(meal)["data"]
        record(
            "chat.meal",
            bool(data.get("reply")),
            {
                "state": data.get("state"),
                "reply": (data.get("reply") or "")[:400],
                "missing_fields": data.get("missing_fields"),
                "proposal": bool(data.get("proposal")),
            },
        )

    conversation = client.get(f"/api/v1/chat/conversations/main/{route_id}")
    messages = envelope(conversation)["data"].get("messages", []) if conversation.status_code == 200 else []
    record(
        "conversation.read",
        [m.get("role") for m in messages] == ["user", "assistant"],
        {"status": conversation.status_code, "roles": [m.get("role") for m in messages]},
    )

    if DEVICE_TOKEN:
        event_id = f"evt_{secrets.token_hex(6)}"
        captured = "2026-12-08T12:00:00Z"
        metadata = {
            "event_id": event_id,
            "occurred_at": captured,
            "direction": "in",
            "direction_state": "confirmed",
            "evidence": {"motion_observed": True},
            "frames": [
                {
                    "frame_id": "f1",
                    "captured_at": captured,
                    "width": SIDE,
                    "height": SIDE,
                    "media_type": "image/png",
                    "byte_size": len(PNG),
                    "sha256": DIGEST,
                    "detections": [],
                }
            ],
        }
        upload = client.post(
            "/api/v1/food-events",
            data={"metadata": json.dumps(metadata), "observed_event_version": "0"},
            # 文件名必须等于 frame_id：后端拿它作为 FrameUpload.frame_id 比对清单。
            files={"files": ("f1", PNG, "image/png")},
            headers={"Authorization": f"Bearer {DEVICE_TOKEN}", "Idempotency-Key": f"e2e-{event_id}"},
        )
        accepted = envelope(upload)["data"] if upload.status_code == 202 else {}
        record(
            "edge.event",
            upload.status_code == 202,
            {"status": upload.status_code, "event_id": accepted.get("event_id"), "body": None if accepted else upload.text[:400]},
        )
        if accepted.get("event_id"):
            detail = client.get(f"/api/v1/food-events/{accepted['event_id']}")
            detail_data = envelope(detail)["data"] if detail.status_code == 200 else {}
            images = detail_data.get("images") or []
            frame = images[0] if images else {}
            record(
                "edge.media_ref",
                bool(frame.get("media_ref")),
                {
                    "media_ref": frame.get("media_ref"),
                    "sha256": frame.get("sha256"),
                    "status": detail.status_code,
                },
            )

    print(json.dumps({"summary": {"passed": sum(1 for r in results if r["ok"]), "total": len(results)}}, ensure_ascii=False))
    return 0 if all(r["ok"] for r in results) else 2


if __name__ == "__main__":
    sys.exit(main())
