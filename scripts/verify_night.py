#!/usr/bin/env python3
"""⑤ 夜间入口验证：取当前证据批 → 组装 NightRequest → 真打一次 night。

证据正文由后端 `/v1/night/evidence` 按批次返回；先取候选 id，再用同一批 id 调用
`night`，确保「回执证据集合 == 请求 evidence_refs」的契约成立。
服务令牌与地址从环境读：AF_NIGHT_BASE、AF_CONNECTOR_BUSINESS_TOKEN。
"""

import json
import os
import sys
import urllib.request
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import probe_entries as p  # noqa: E402

BASE = os.environ.get("AF_NIGHT_BASE", "http://127.0.0.1:8000")
TOKEN = os.environ.get("AF_CONNECTOR_BUSINESS_TOKEN", "")


def fetch_evidence(limit: int = 10) -> tuple[dict, list[dict]]:
    if len(TOKEN) < 32:
        raise SystemExit("需要 AF_CONNECTOR_BUSINESS_TOKEN")
    request = urllib.request.Request(
        BASE + "/v1/night/evidence/candidates",
        headers={"authorization": f"Bearer {TOKEN}"},
        method="GET",
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        data = json.loads(response.read())["data"]
    return data, data["evidence"][:limit]


def build_request(evidence: list[dict]) -> dict:
    refs = [item["evidence_id"] for item in evidence]
    task_id, context_id = f"task_{uuid.uuid4().hex}", f"ctx_{uuid.uuid4().hex}"
    return {
        "entry": "night",
        "input": {
            "scope": {"household_id": p.HOUSEHOLD, "task_id": task_id, "input_version": 1},
            "request": {
                "request_id": f"req_{uuid.uuid4().hex}",
                "task_id": task_id,
                "invocation_id": f"inv_{uuid.uuid4().hex}",
                "context_id": context_id,
                "execution_not_after": p.stamp(150),
                "reply_deadline_at": p.stamp(300),
                "batch_id": f"batch_{uuid.uuid4().hex}",
                "expected_profile_version": 0,
                "evidence_refs": refs,
                "checkpoint_id": f"ckpt_{uuid.uuid4().hex}",
            },
        },
    }


def describe(window: dict, evidence: list[dict]) -> None:
    print(f"证据窗口 {window['window_start']} → {window['window_end']}，共 {len(evidence)} 条")
    for item in evidence:
        print(" -", item["evidence_id"], item["kind"], item["feedback_text"])


def main() -> int:
    window, evidence = fetch_evidence()
    describe(window, evidence)
    if not evidence:
        raise SystemExit("当前窗口没有证据，night 无法验证")
    ok = p.invoke("night", build_request(evidence))
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
