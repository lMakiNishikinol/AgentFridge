"""本地一次性触发 ⑤ 夜间批次：读 JSON 证据批 → NightBatchRunner → 打印回执。

这不是常驻调度器，只用于本机手工跑一批：读取一个 JSON 文件、装配证据读取、
（可选）DeepSeek 模型提取和（可选）T07 写回，然后打印每个批次的运行时回执。
数据库增量读取与定时触发由 A 的本地调度负责，不在本脚本内。

输入文件（UTF-8 JSON）：

    {
      "requests": [ NightRequest, ... ],
      "batches": [ NightEvidenceBatch, ... ],
      "proposals": {                      // 可选；提供才做 T07 写回
        "<batch_id>": {
          "result_ref": "...",
          "expected_proposal_version": 1,
          "payload_hash": "<64 位十六进制>"
        }
      }
    }

环境变量（密钥只从环境变量读取，绝不写进代码或仓库）：

    DEEPSEEK_API_KEY      必需（真实模型提取）；未设置时只聚合结构化偏好
    DEEPSEEK_MODEL        默认 deepseek-flash
    DEEPSEEK_BASE_URL     默认 https://api.deepseek.com/v1
    AGENTFRIDGE_MCP_ENDPOINT / AGENTFRIDGE_MCP_TOKEN /
    AGENTFRIDGE_MCP_PROTOCOL_VERSION    T07 出网；提供 proposals 时必需

用法：

    .\\.venv\\Scripts\\python.exe scripts\\night_run_once.py evidence.json
"""

import argparse
import json
import os
import sys
from pathlib import Path

from fridge_bridge.runtime import NightRequest
from langchain_core.runnables import RunnableLambda
from pydantic import SecretStr

from fridge_agents.errors import AgentFailure
from fridge_agents.orchestration.transport.adapters import StreamableMCPClient, ToolExecutor
from fridge_agents.orchestration.checkpoints import FileCheckpointSaver
from fridge_agents.orchestration.night import NightBatchRunner
from fridge_agents.orchestration.night_model import build_chat, build_model_extractor
from fridge_agents.orchestration.night_writeback import (
    NightCommitTarget,
    build_commit_night,
    build_reconcile_night,
)
from fridge_agents.orchestration.preferences import build_night_handler
from fridge_agents.orchestration.runtime import AgentRuntime
from fridge_agents.orchestration.tools import build_orchestration_tools


def _fail(message: str) -> dict:
    return {"mode": "night_run_once", "ok": False, "error": message}


def _targets(packet: dict, requests: list[NightRequest]) -> dict[str, NightCommitTarget]:
    raw = packet.get("proposals") or {}
    if not isinstance(raw, dict):
        raise ValueError("proposals 必须是 batch_id 到提案绑定的映射")
    targets = {key: NightCommitTarget(**value) for key, value in raw.items()}
    if targets:
        missing = sorted({item.batch_id for item in requests} - set(targets))
        if missing:
            raise ValueError("proposals 缺少批次：" + "、".join(missing))
    return targets


def _mcp_transport() -> StreamableMCPClient:
    endpoint = os.environ.get("AGENTFRIDGE_MCP_ENDPOINT", "").strip()
    token = os.environ.get("AGENTFRIDGE_MCP_TOKEN", "").strip()
    version = os.environ.get("AGENTFRIDGE_MCP_PROTOCOL_VERSION", "").strip()
    if not (endpoint and token and version):
        raise ValueError(
            "T07 写回需要 AGENTFRIDGE_MCP_ENDPOINT、AGENTFRIDGE_MCP_TOKEN、"
            "AGENTFRIDGE_MCP_PROTOCOL_VERSION"
        )
    return StreamableMCPClient(endpoint, SecretStr(token), protocol_version=version)


def _unused(_):
    raise RuntimeError("夜间一次性脚本不调用识图或食品分析智能体")


def run(packet: dict, state_dir: Path) -> dict:
    requests = [NightRequest.model_validate(item) for item in packet["requests"]]
    batches = {item["batch_id"]: item for item in packet["batches"]}
    targets = _targets(packet, requests)

    def evidence_provider(request: NightRequest):
        if request.batch_id not in batches:
            raise AgentFailure("NIGHT_EVIDENCE_INVALID", "缺少该批次的证据正文")
        return batches[request.batch_id]

    # 未配置密钥时不发真实模型请求，回执里如实标注，不把未接入写成已接入。
    extractor = None
    if os.environ.get("DEEPSEEK_API_KEY", "").strip():
        extractor = build_model_extractor(build_chat())
        model_mode = "deepseek"
    else:
        model_mode = "disabled"

    handler = build_night_handler(evidence_provider, model_extractor=extractor)
    unused = RunnableLambda(_unused)
    tools = build_orchestration_tools(unused, unused, night_handler=handler)

    commit = reconcile = None
    writeback_mode = "disabled"
    if targets:
        transport = _mcp_transport()

        def executor_for(request: NightRequest) -> ToolExecutor:
            return ToolExecutor(
                state_dir / "operations",
                request.request_id,
                request.context_id,
                transport,
            )

        def commit(request: NightRequest, payload):
            return build_commit_night(executor_for, targets[request.batch_id])(
                request, payload
            )

        def reconcile(request: NightRequest, payload):
            return build_reconcile_night(executor_for, targets[request.batch_id])(
                request, payload
            )

        writeback_mode = "fridge_profile_commit"

    runtime = AgentRuntime(
        tools,
        checkpointer=FileCheckpointSaver(state_dir / "checkpoints"),
        commit_night=commit,
        reconcile_night=reconcile,
    )
    runner = NightBatchRunner(runtime, state_dir / "batches")
    return {
        "mode": {
            "kind": "night_run_once",
            "model": model_mode,
            "writeback": writeback_mode,
            "state_dir": str(state_dir),
        },
        "results": runner.run_once(requests),
        "notice": (
            "本地一次性触发；真实模型提取需 DEEPSEEK_API_KEY，"
            "T07 写回需 proposals 与 MCP 出网环境变量。"
        ),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="一次性触发夜间偏好批次（本地，非调度器）")
    parser.add_argument("evidence_file", type=Path, help="包含 requests/batches/proposals 的 JSON")
    parser.add_argument(
        "--state-dir",
        type=Path,
        default=Path(".local/night"),
        help="运行状态目录（checkpoint、批次与工具操作登记），默认 .local/night",
    )
    args = parser.parse_args(argv)
    try:
        packet = json.loads(args.evidence_file.read_text(encoding="utf-8-sig"))
        report = run(packet, args.state_dir)
    except (AgentFailure, ValueError, KeyError, TypeError, OSError) as exc:
        # 不回显文件内容或凭据：只报告失败类别与安全摘要。
        message = exc.detail.message if isinstance(exc, AgentFailure) else str(exc)
        print(json.dumps(_fail(message), ensure_ascii=False, indent=2))
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
