"""复用已安装 CLI 的官方认证解析；解析结果不返回认证值，也不复制凭据文件。"""

import json
import subprocess
from pathlib import Path

from fridge_agents.config import Workspace
from fridge_agents.errors import AgentFailure
from fridge_agents.vision.providers import BailianCLIProvider


class BailianConnection:
    def __init__(self, workspace: Workspace):
        self.workspace = workspace
        self.locator = BailianCLIProvider(workspace)
        self._inspection = None

    def call(self, action: str, **payload) -> dict:
        if action != "inspect" and self._inspection is not None:
            payload["expected_endpoint"] = self._inspection["endpoint"]
        node, _ = self.locator._node_command()
        bridge = self.workspace.inside(Path(__file__).parent / "js" / "bailian_bridge.mjs")
        try:
            environment = self.locator._cli_environment()
            response = subprocess.run([str(node), str(bridge)], cwd=self.workspace.root, env=environment,
                                      input=json.dumps({"workspace": str(self.workspace.root), "action": action, **payload}, ensure_ascii=False),
                                      capture_output=True, encoding="utf-8", errors="replace", timeout=135, check=False)
            result = json.loads(response.stdout)
        except subprocess.TimeoutExpired as exc:
            raise AgentFailure("MODEL_TIMEOUT", "模型适配进程调用超时") from exc
        except (OSError, ValueError) as exc:
            raise AgentFailure("BAILIAN_BRIDGE_FAILED", "无法启动适配进程或读取有效响应") from exc
        if not isinstance(result, dict):
            raise AgentFailure("BAILIAN_BRIDGE_FAILED", "适配进程返回了无效对象")
        if result.get("error"):
            raise AgentFailure(result["error"]["code"], result["error"]["message"])
        if response.returncode:
            raise AgentFailure("BAILIAN_BRIDGE_FAILED", "模型适配进程异常退出")
        return result

    def inspect(self) -> dict:
        if self._inspection is None:
            self._inspection = self.call("inspect")
        return self._inspection
