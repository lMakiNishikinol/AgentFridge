"""生产装配的真实链路验收：只经唯一入口（AgentArts R02 dispatch）发消息。

环境来自 `--env` 指定的 KEY=VALUE 文件（云服务器后端 / relay / RAG 的真实凭据），
不注入任何测试替身：工具走公网 MCP 中转 → connector → FastAPI → PostgreSQL，
检索走 RAG HTTP，模型走真实 DeepSeek/百炼。

    python scripts/verify_main_wiring.py --env .local/wiring.env --scenario all

输出每个场景的入口回执、走过的 LangGraph 节点、以及后端真实结果引用。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
import types
import uuid
from pathlib import Path

AGENTS_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(AGENTS_ROOT / "src"))

HOUSEHOLD = ""


def load_env(path: Path) -> None:
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ[key.strip()] = value


class StubApp:
    """Collects the SDK decorators so the real entry function can be called locally."""

    def __init__(self):
        self.handlers = {}

    def entrypoint(self, fn):
        self.handlers["entrypoint"] = fn
        return fn

    def ping(self, fn=None):
        if fn is None:
            return lambda inner: inner
        self.handlers["ping"] = fn
        return fn


def ident(prefix: str) -> str:
    return prefix + uuid.uuid4().hex[:20]


class Driver:
    def __init__(self, runtime, authorize):
        from fridge_agents.orchestration.transport.agentarts import create_agentarts_app

        self.runtime = runtime
        self.app = StubApp()
        create_agentarts_app(runtime, authorize, app_factory=lambda: self.app)
        self.context = types.SimpleNamespace(
            headers={"x-hw-agentgateway-user-id": "platform-iam"}
        )
        self.thread_id = ident("thread_")
        self.round = 0
        self.trace: list[dict] = []

    def invoke(self, text: str, *, reply_to: str | None = None, conditions=None, entry="R02", extra=None, trace=True):
        self.round += 1
        previous = next(
            (item for item in self.trace if item["request"]["request_id"] == reply_to), None
        )
        task_id = previous["request"]["task_id"] if previous else ident("task_")
        thread_id = previous["request"]["thread_id"] if previous else self.thread_id
        request = {
            "request_id": ident("req_"),
            "task_id": task_id,
            "invocation_id": ident("inv_"),
            "context_id": ident("ctx_"),
            "execution_not_after": _future(600),
            "reply_deadline_at": _future(900),
            "agent": "main",
            "route_id": previous["request"]["route_id"] if previous else uuid.uuid4().hex[:8],
            "thread_id": thread_id,
            "checkpoint_id": ident("ckpt_"),
            "query": text,
        }
        if reply_to:
            request["reply_to_request_id"] = reply_to
        scope = {"household_id": HOUSEHOLD, "task_id": request["task_id"], "input_version": self.round}
        if entry == "R01":
            # 设备入口由授权器写入 local_images，不需要 scope 字段。
            payload = {"entry": entry, "input": dict(extra or {})}
        else:
            payload = {"entry": entry, "input": {"scope": scope, "request": request}}
            if conditions:
                payload["input"]["conditions"] = conditions
            if extra:
                payload["input"].update(extra)
        started = time.time()
        base = self._history_size()
        result = asyncio.run(self.app.handlers["entrypoint"](payload, self.context))
        elapsed = round(time.time() - started, 1)
        nodes = self.nodes(request, scope, base) if trace else ["device_graph"]
        record = {"text": text, "elapsed_s": elapsed, "nodes": nodes, "response": result, "request": request}
        self.trace.append(record)
        return record

    def _history_size(self) -> int:
        try:
            return len(list(self.runtime.main.get_state_history(self._config())))
        except Exception:
            return 0

    def _config(self):
        from fridge_agents.orchestration.main import MainInput

        value = MainInput.model_validate(
            {
                "request": {
                    "request_id": "req_probe",
                    "task_id": "task_probe",
                    "invocation_id": "inv_probe",
                    "context_id": "ctx_probe",
                    "execution_not_after": _future(600),
                    "reply_deadline_at": _future(900),
                    "agent": "main",
                    "route_id": "00000000",
                    "thread_id": self.thread_id,
                    "checkpoint_id": "ckpt_probe",
                    "query": "probe",
                },
                "scope": {"household_id": HOUSEHOLD, "task_id": "task_probe", "input_version": 0},
                "route": "auto",
                "context": None,
                "conditions": {},
            }
        )
        return self.runtime.config(value)

    def nodes(self, request, scope, base: int = 0) -> list[str]:
        from fridge_agents.orchestration.main import MainInput

        value = MainInput.model_validate(
            {
                "request": request,
                "scope": scope,
                "route": "auto",
                "context": None,
                "conditions": {},
            }
        )
        config = self.runtime.config(value)
        seen: list[str] = []
        try:
            # 每个 checkpoint 的 next 是「本步将要执行的节点」，按时间正序即调用顺序。
            history = list(self.runtime.main.get_state_history(config))
            for snapshot in reversed(history[: max(0, len(history) - base)]):
                for name in snapshot.next or ():
                    if name not in seen:
                        seen.append(name)
        except Exception as exc:
            print("   [debug] history:", type(exc).__name__, exc)
        return seen


def _future(seconds: int) -> str:
    from datetime import UTC, datetime, timedelta

    return (datetime.now(UTC) + timedelta(seconds=seconds)).isoformat()


def show(label: str, record: dict) -> None:
    response = record["response"]
    print(f"\n[{label}] {record['elapsed_s']}s nodes={record['nodes']}")
    print(
        "  state=%s stage=%s review=%s domain=%s"
        % (
            response.get("state"),
            response.get("stage"),
            response.get("review_status"),
            response.get("domain"),
        )
    )
    print("  reply=", (response.get("reply") or "")[:300])
    if response.get("missing_fields"):
        print("  missing=", response["missing_fields"])
    if response.get("result_ref"):
        print("  result_ref=", response["result_ref"])
    if response.get("error"):
        print("  error=", response["error"])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--env", required=True)
    parser.add_argument("--scenario", default="all")
    parser.add_argument("--report", default="")
    args = parser.parse_args()
    load_env(Path(args.env))
    global HOUSEHOLD
    HOUSEHOLD = os.environ["AF_HOUSEHOLD_ID"]

    from fridge_agents.deploy.factory import build
    from fridge_agents.deploy.settings import Settings

    settings = Settings.from_env()
    print(
        "装配：",
        json.dumps(settings.entry_flags, ensure_ascii=False),
        "tools=",
        sorted(settings.entry_flags),
    )
    runtime, authorize = build(settings)
    tools = sorted(runtime.tools.enabled)
    print("已装配工具：", tools)
    print("提案复核：", runtime.tools.enabled, "review_mcp=", settings.review_mcp is not None)
    driver = Driver(runtime, authorize)

    which = args.scenario
    if which in {"all", "query"}:
        show("S1 普通查询", driver.invoke("冰箱里现在有什么？"))
    if which in {"all", "health"}:
        record = driver.invoke("记住：我们全家以后都不吃香菜")
        show("S2 画像", record)
        response = record["response"]
        if response.get("state") == "needs_input":
            record = driver.invoke("就是全都不吃香菜，长期有效", reply_to=response["request_id"])
            show("S2b 画像补答", record)
    if which in {"all", "meal"}:
        record = driver.invoke("今晚两个人吃什么？家里有土豆")
        show("S3 用餐", record)
        response = record["response"]
        for _ in range(2):
            if response.get("state") != "needs_input":
                break
            record = driver.invoke("两个人，晚餐，没有忌口", reply_to=response["request_id"])
            show("S3b 用餐补答", record)
            response = record["response"]
    if which in {"all", "composite"}:
        record = driver.invoke("记住我们家喜欢吃土豆，另外今晚两个人吃什么？")
        show("S4 复合", record)
        response = record["response"]
        if response.get("state") == "needs_input":
            record = driver.invoke("晚餐", reply_to=response["request_id"])
            show("S4b 复合补答", record)
    if which in {"all", "vision"}:
        media_ref = os.environ["AF_VISION_MEDIA_REF"]
        import httpx

        # 媒体授权要打真实业务后端公网地址：由 AF_PUBLIC_ORIGIN 注入，不写死在仓库里。
        public_origin = os.environ.get("AF_PUBLIC_ORIGIN", "").strip().rstrip("/")
        if not public_origin:
            print(
                "\n[SKIP] S5 识图：未设置 AF_PUBLIC_ORIGIN（业务后端公网地址），跳过媒体授权取图与识图。"
            )
        else:
            grant = httpx.get(
                f"{public_origin}/api/v1/service/media/{media_ref}",
                headers={
                    "Authorization": f"Bearer {os.environ['AGENTFRIDGE_MEDIA_SERVICE_TOKEN']}"
                },
                timeout=30,
            ).json()
            show(
                "S5 识图",
                driver.invoke(
                    "",
                    entry="R01",
                    extra={
                        "request": {
                            "request_id": ident("req_"),
                            "task_id": ident("task_"),
                            "event_id": ident("event_"),
                            "observed_event_version": 0,
                            "inference_run_id": ident("run_"),
                            "images": [
                                {
                                    "frame_id": ident("frame_"),
                                    "media_ref": media_ref,
                                    "sha256": grant["sha256"],
                                }
                            ],
                        }
                    },
                    trace=False,
                ),
            )
    if which in {"all", "night"}:
        import httpx

        base = os.environ["AGENTFRIDGE_NIGHT_EVIDENCE_URL"]
        token = os.environ["AGENTFRIDGE_NIGHT_EVIDENCE_TOKEN"]
        with httpx.Client(base_url=base, timeout=30) as client:
            candidates = client.get(
                "/v1/night/evidence/candidates",
                headers={"Authorization": f"Bearer {token}"},
            ).json()["data"]
        items = candidates["evidence"]
        # 只取带偏好倾向的原话或真实食用行为：模型要求推测值必须逐字出现在证据正文里。
        hints = ("喜欢", "不吃", "清淡", "忌口", "偏好", "爱吃", "少放")
        picked = [
            i
            for i in items
            if any(h in (i.get("feedback_text") or "") for h in hints)
            or i.get("kind") in {"recipe_eaten", "recipe_prepared"}
        ]
        override = os.environ.get("AF_NIGHT_REFS")
        refs = (
            [item for item in override.split(",") if item]
            if override
            else [i["evidence_id"] for i in (picked or items)][:10]
        )
        night_request = {
            "request_id": ident("req_"),
            "task_id": ident("task_"),
            "invocation_id": ident("inv_"),
            "context_id": HOUSEHOLD,
            "execution_not_after": _future(600),
            "reply_deadline_at": _future(900),
            "batch_id": ident("batch_"),
            "expected_profile_version": int(os.environ.get("AF_PROFILE_VERSION", "1")),
            "evidence_refs": refs,
            "checkpoint_id": ident("ckpt_"),
        }
        payload = {
            "entry": "night",
            "input": {
                "scope": {"household_id": HOUSEHOLD, "task_id": night_request["task_id"]},
                "request": night_request,
            },
        }
        result = asyncio.run(driver.app.handlers["entrypoint"](payload, driver.context))
        show("S6 夜间", {"response": result, "elapsed_s": 0, "nodes": ["night", "prepare_night_response", "commit_night"]})
    if args.report:
        Path(args.report).write_text(
            json.dumps(driver.trace, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
