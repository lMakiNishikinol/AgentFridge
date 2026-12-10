r"""③ 画像处理器真实调用检查：会真实调用 DeepSeek，默认不进入任何自动测试。

用法（PowerShell，密钥只在当前进程环境变量里）：

    $env:DEEPSEEK_API_KEY = "sk-..."
    $env:DEEPSEEK_MODEL = "deepseek-flash"        # 可选，默认 deepseek-flash
    .\.venv\Scripts\python.exe scripts\health_live_check.py

`--explicit-profile` 指向一个 HealthChanges 结构的 JSON 文件（例如
`{"excluded_foods": ["花生"], "preferences": ["微辣"]}`），用于验证冲突补问。

退出码：0 得到草稿或补问；1 模型失败或输出不合规；2 配置缺失（默认不联网）。
"""

import argparse
import json
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "apps/agents/src"), str(ROOT / "packages/bridge-contracts/src")]
os.environ.update(LANGSMITH_TRACING="false", LANGCHAIN_TRACING_V2="false")

from fridge_agents.config import Workspace  # noqa: E402 - 路径就绪后才能导入

Workspace(ROOT).configure_process()  # 缓存与临时目录留在工作区内；须在导入图节点前调用

from fridge_agents.errors import AgentFailure  # noqa: E402
from fridge_agents.orchestration.health import (  # noqa: E402
    DEFAULT_MODEL,
    ENV_API_KEY,
    ENV_MODEL,
    PROVIDER,
    build_health_handler,
)
from fridge_bridge.business import ContextResult, HealthChanges  # noqa: E402
from fridge_bridge.runtime import PlannerRequest  # noqa: E402

DEFAULT_QUERY = "以后海鲜过敏，全家少盐，每天能量目标1800千卡"


def build_request(query: str) -> PlannerRequest:
    now = datetime.now(UTC)
    return PlannerRequest(
        request_id="request-health-live",
        task_id="task-health-live",
        invocation_id="planner-health-live",
        context_id="context-health-live",
        checkpoint_id="checkpoint-health-live",
        agent="main",
        route_id="0123abcd",
        thread_id="thread-health-live",
        query=query,
        execution_not_after=now + timedelta(minutes=10),
        reply_deadline_at=now + timedelta(minutes=20),
    )


def build_context(explicit: HealthChanges | None) -> ContextResult:
    return ContextResult.model_validate(
        {
            "context_id": "context-health-live",
            "versions": {"inventory_version": 1, "profile_version": 2},
            "inventory": [],
            "profile": {
                "explicit": explicit.model_dump(mode="json") if explicit else None,
                "inferred": [],
            },
            "candidates": [],
            "evidence": [],
            "missing_fields": [],
        }
    )


def load_explicit(path: Path | None) -> HealthChanges | None:
    if path is None:
        return None
    # Windows 编辑器常存成带 BOM 的 UTF-8，这里一并接受。
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    return HealthChanges.model_validate(raw)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--query", default=DEFAULT_QUERY, help="用户原话；连续两轮可用换行合并")
    parser.add_argument("--explicit-profile", type=Path, help="现有明确画像的 JSON 文件")
    parser.add_argument("--output", type=Path, help="写入 JSON 报告，省略时输出到 stdout")
    args = parser.parse_args(argv)

    if not (os.environ.get(ENV_API_KEY) or "").strip():
        sys.stderr.write(
            f"未设置 {ENV_API_KEY}：本脚本会真实调用模型，请先在当前进程环境变量里配置。\n"
        )
        return 2
    try:
        handler = build_health_handler()
    except AgentFailure as exc:
        sys.stderr.write(f"模型连接装配失败：{exc.detail.code} {exc.detail.message}\n")
        return 2

    request_ = build_request(args.query)
    context = build_context(load_explicit(args.explicit_profile))
    result = handler(request_, context)
    report = {
        "provider": PROVIDER,
        "model": (os.environ.get(ENV_MODEL) or "").strip() or DEFAULT_MODEL,
        "real_model_called": True,
        "query": request_.query,
        "explicit_profile_version": context.versions.profile_version,
        "outcome": "failed"
        if result.error
        else "needs_input"
        if result.missing_fields
        else "proposal"
        if result.proposal
        else "reply",
        "result": result.model_dump(mode="json"),
    }
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output is None:
        sys.stdout.write(text)
    else:
        with args.output.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
    return int(result.error is not None)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
