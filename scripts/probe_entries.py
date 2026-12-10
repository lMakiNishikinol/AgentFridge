#!/usr/bin/env python3
"""云端入口探针：R02（query/meal）、night、R01 逐个真打一次 AgentArts 运行时。

    python scripts/probe_entries.py --entry R02,night
    python scripts/probe_entries.py --entry R01 --media-ref REF --sha256 HEX --event-id EVT

判定不用 CLI 退出码：响应里只要有 `error` 键（EntryResponse 恒有，成功时为 null），
`agentarts invoke` 就会打印 `ERROR: None` 并返回失败。这里直接调数据面拿原始 JSON。
"""

import argparse
import datetime
import json
import os
import sys
import uuid

AGENT = os.environ.get("AGENTARTS_AGENT", "agentfridge")
REGION = os.environ.get("AGENTARTS_REGION", "cn-southwest-2")
DATA_ENDPOINT = os.environ.get(
    "AGENTARTS_DATA_ENDPOINT",
    "https://defaultgw-mi2tmmbrg4.cn-southwest-2.huaweicloud-agentarts.com",
)
HOUSEHOLD = os.environ.get(
    "AF_PROBE_HOUSEHOLD", "home_00fb2cb715c7ef62273f11f202ef7df3"
)


def stamp(seconds: int) -> str:
    moment = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=seconds)
    return moment.isoformat().replace("+00:00", "Z")


def request_block(query: str, task_id: str, context_id: str) -> dict:
    return {
        "request_id": f"req_{uuid.uuid4().hex}",
        "task_id": task_id,
        "invocation_id": f"inv_{uuid.uuid4().hex}",
        "context_id": context_id,
        "execution_not_after": stamp(150),
        "reply_deadline_at": stamp(300),
        "agent": "main",
        "route_id": uuid.uuid4().hex[:8],
        "thread_id": f"th_{uuid.uuid4().hex}",
        "checkpoint_id": f"ckpt_{uuid.uuid4().hex}",
        "query": query,
    }


def r02(query: str) -> dict:
    task_id, context_id = f"task_{uuid.uuid4().hex}", f"ctx_{uuid.uuid4().hex}"
    return {
        "entry": "R02",
        "input": {
            "scope": {"household_id": HOUSEHOLD, "task_id": task_id, "input_version": 1},
            "request": request_block(query, task_id, context_id),
        },
    }


def night() -> dict:
    task_id, context_id = f"task_{uuid.uuid4().hex}", f"ctx_{uuid.uuid4().hex}"
    request = {
        "request_id": f"req_{uuid.uuid4().hex}",
        "task_id": task_id,
        "invocation_id": f"inv_{uuid.uuid4().hex}",
        "context_id": context_id,
        "execution_not_after": stamp(150),
        "reply_deadline_at": stamp(300),
        "batch_id": f"batch_{uuid.uuid4().hex}",
        "expected_profile_version": 0,
        "evidence_refs": ["ev_1"],
        "checkpoint_id": f"ckpt_{uuid.uuid4().hex}",
    }
    return {
        "entry": "night",
        "input": {
            "scope": {"household_id": HOUSEHOLD, "task_id": task_id, "input_version": 1},
            "request": request,
        },
    }


def r01(media_ref: str, digest: str, event_id: str) -> dict:
    """R01 入参是 VisionRequest：只认事件与图片，不带 R02 的调用元数据。"""
    return {
        "entry": "R01",
        "input": {
            "request": {
                "request_id": f"req_{uuid.uuid4().hex}",
                "task_id": f"task_{uuid.uuid4().hex}",
                "event_id": event_id,
                "observed_event_version": 0,
                "inference_run_id": f"run_{uuid.uuid4().hex}",
                "images": [{"frame_id": "f1", "media_ref": media_ref, "sha256": digest}],
            }
        },
    }


def invoke(name: str, payload: dict, *, allow_error: tuple[str, ...] = ()) -> bool:
    """真打一次入口；`allow_error` 里的错误码算"已打通但未启用"，不算失败。"""
    from agentarts.sdk.service.http_client import SignMode
    from agentarts.sdk.service.runtime_client import RuntimeClient

    client = RuntimeClient(
        data_endpoint=DATA_ENDPOINT,
        region_id=REGION,
        sign_mode=SignMode.V11_HMAC_SHA256,
    )
    try:
        result = client.invoke_agent(
            agent_name=AGENT,
            session_id=str(uuid.uuid4()),
            payload=json.dumps(payload, ensure_ascii=False),
            timeout=600,
        )
    except Exception as exc:
        print(f"[{name}] 调用失败 {type(exc).__name__}: {str(exc)[:400]}")
        return False
    if not isinstance(result, dict):
        print(f"[{name}] 流式响应（未按契约返回 JSON）")
        return False
    state = result.get("state")
    error = result.get("error") or {}
    print(f"[{name}] state={state} error={result.get('error')}")
    print(json.dumps(result, ensure_ascii=False)[:900])
    if error.get("code") in allow_error:
        print(f"[{name}] 入口已打通，{error.get('code')} 属已知未启用项")
        return True
    # no_food_evidence 是 R01 的正常终态：模型没看到食物。
    return state in {"succeeded", "needs_input", "no_food_evidence"} and not error


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--entry", default="R02,night")
    parser.add_argument("--media-ref", default="")
    parser.add_argument("--sha256", default="")
    parser.add_argument("--event-id", default="")
    args = parser.parse_args()

    ok = True
    for entry in [item.strip() for item in args.entry.split(",") if item.strip()]:
        if entry == "R02":
            ok &= invoke("R02.query", r02("冰箱里有什么？"))
            ok &= invoke("R02.meal", r02("今晚吃什么，两个人，清淡一点"))
        elif entry == "night":
            ok &= invoke("night", night())
        elif entry == "R01":
            if not (args.media_ref and args.sha256 and args.event_id):
                raise SystemExit("R01 需要 --media-ref、--sha256 与 --event-id")
            ok &= invoke("R01", r01(args.media_ref, args.sha256, args.event_id))
        else:
            raise SystemExit(f"未知入口 {entry}")
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
