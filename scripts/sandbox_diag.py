"""在云上沙箱内直接跑一次 R02，并把被吞掉的异常打出来。"""
import datetime
import json
import traceback

import fridge_agents.orchestration.transport.adapters as A
from fridge_agents.deploy.factory import build

orig_validate = A.ToolExecutor._validate


def patched_validate(self, tool, call, result):
    try:
        return orig_validate(self, tool, call, result)
    except Exception:
        print("VALIDATE_FAIL")
        traceback.print_exc()
        print("RAW_RESULT", json.dumps(result, ensure_ascii=False)[:800])
        raise


orig_unknown = A.ToolExecutor._unknown


def patched_unknown(self):
    print("UNKNOWN_TRIGGERED")
    return orig_unknown(self)


orig_execute = A.ToolExecutor._execute


def patched_execute(self, *args, **kwargs):
    print("EXECUTE_START", args[0] if args else kwargs.get("tool"))
    out = orig_execute(self, *args, **kwargs)
    print("EXECUTE_END", out.ok, out.error and out.error.code)
    return out


A.ToolExecutor._validate = patched_validate
A.ToolExecutor._unknown = patched_unknown
A.ToolExecutor._execute = patched_execute

runtime, authorize = build()
now = datetime.datetime.now(datetime.timezone.utc)


def iso(d):
    return (now + datetime.timedelta(seconds=d)).isoformat().replace("+00:00", "Z")


task, ctx = "task_dbg1", "ctx_dbg1"
payload = {
    "scope": {
        "household_id": "home_00fb2cb715c7ef62273f11f202ef7df3",
        "task_id": task,
        "input_version": 1,
    },
    "request": {
        "request_id": "req_dbg1",
        "task_id": task,
        "invocation_id": "inv_dbg1",
        "context_id": ctx,
        "execution_not_after": iso(150),
        "reply_deadline_at": iso(300),
        "agent": "main",
        "route_id": "a3f18c02",
        "thread_id": "th_dbg1",
        "checkpoint_id": "ckpt_dbg1",
        "query": "冰箱里有什么？",
    },
}
print("PLAN_START")
print(runtime.plan(payload).model_dump_json())
