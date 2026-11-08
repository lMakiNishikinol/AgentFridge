"""模型边界：真实百炼 CLI 与显式的历史响应重放；不保存密钥。"""

import hashlib
import json
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Protocol

from langchain_core.prompt_values import ChatPromptValue

from fridge_agents.config import Workspace
from fridge_agents.errors import AgentFailure


@dataclass(frozen=True)
class ProviderReply:
    content: str
    model: str
    request_id: str
    completed_at: datetime


class VisionProvider(Protocol):
    mode: Literal["live", "replay", "test"]

    def describe(self, image: Path, prompt: ChatPromptValue) -> ProviderReply: ...


def read_completion(raw: dict, completed_at: datetime) -> ProviderReply:
    try:
        if not isinstance(raw, dict):
            raise ValueError
        if raw.get("error") or raw["object"] != "chat.completion":
            raise ValueError
        choice = raw["choices"][0]
        if choice["finish_reason"] != "stop":
            raise AgentFailure("MODEL_INCOMPLETE", "模型响应未正常结束，不能当成识别成功")
        content = choice["message"]["content"]
        if not isinstance(content, str) or not content.strip():
            raise ValueError
        if any(not isinstance(raw.get(key), str) or not raw[key] for key in ["model", "id"]):
            raise ValueError
        return ProviderReply(content, raw["model"], raw["id"], completed_at)
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise AgentFailure("INVALID_PROVIDER_RESPONSE", "CLI 未返回有效的模型完成响应") from exc


class BailianCLIProvider:
    mode = "live"

    def __init__(self, workspace: Workspace, launcher: Path | None = None,
                 model: str = "qwen3.8-flash", timeout: int = 120):
        self.workspace = workspace
        self.launcher = workspace.inside(launcher or "bl.cmd")
        self.model = model
        self.timeout = timeout

    def describe(self, image: Path, prompt: ChatPromptValue) -> ProviderReply:
        image = self.workspace.inside(image)
        if not self.launcher.is_file():
            raise AgentFailure("CLI_NOT_FOUND", "工作区内未找到百炼 CLI 启动器")
        # Windows .cmd 会再次经过 cmd.exe。不要把任意模型提示词拼进 shell。
        # 读取已有启动器中的固定 node + .mjs 路径，直接用参数数组启动 Node。
        # CLI 鉴权与 F 盘目录配置仍由同目录 env.cmd 加载到隔离子进程。
        try:
            environment = self._cli_environment()
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise AgentFailure("CLI_CONFIG_FAILED", "加载现有 CLI 配置失败或超时") from exc
        node, script = self._node_command()
        args = [str(node), str(script), "vision", "describe", "--image", str(image),
                "--model", self.model, "--prompt", prompt.to_string(),
                "--output", "json", "--timeout", str(self.timeout)]
        try:
            result = subprocess.run(args, cwd=self.workspace.root, env=environment,
                                    capture_output=True, encoding="utf-8", errors="replace",
                                    timeout=self.timeout + 20, check=False)
        except subprocess.TimeoutExpired as exc:
            raise AgentFailure("MODEL_TIMEOUT", "百炼 CLI 调用超时") from exc
        except OSError as exc:
            raise AgentFailure("CLI_START_FAILED", "无法启动百炼 CLI，请检查本地启动器") from exc
        if result.returncode:
            # 不回传 stderr 原文，避免第三方异常夹带认证信息。
            lower = (result.stderr + result.stdout).lower()
            code, message = "CLI_FAILED", f"百炼 CLI 调用失败（退出码 {result.returncode}）"
            for markers, candidate, explanation in [
                (("401", "unauthorized", "invalid_api_key"), "AUTH_FAILED", "CLI 现有认证无效或已过期"),
                (("403", "permission denied"), "ACCESS_DENIED", "账号无权调用该模型"),
                (("429", "rate limit", "quota"), "RATE_LIMITED", "模型调用限流或配额不足"),
            ]:
                if any(marker in lower for marker in markers):
                    code, message = candidate, explanation
                    break
            raise AgentFailure(code, message)
        try:
            raw = json.loads(result.stdout.lstrip("\ufeff"))
        except json.JSONDecodeError as exc:
            raise AgentFailure("INVALID_CLI_JSON", "CLI 输出不是有效 JSON") from exc
        reply = read_completion(raw, datetime.now(UTC))
        if reply.model != self.model:
            raise AgentFailure("MODEL_MISMATCH", "CLI 返回的模型与指定模型不一致")
        return reply

    def _node_command(self) -> tuple[Path, Path]:
        import re
        # 只解析本工作区已安装的固定启动器格式，不执行其中任意命令。
        text = self.launcher.read_text(encoding="utf-8-sig")
        match = re.search(r'^"([^"\r\n]+node\.exe)"\s+"([^"\r\n]+\.mjs)"\s+%\*', text, re.M | re.I)
        if not match:
            raise AgentFailure("CLI_LAYOUT_UNSUPPORTED", "CLI 启动器格式变化，需要更新模型适配器")
        script_text = match[2].replace("%~dp0", str(self.launcher.parent) + "\\")
        if "%" in script_text:
            raise AgentFailure("CLI_LAYOUT_UNSUPPORTED", "启动器使用了尚不支持的动态路径")
        node, script = Path(match[1]), self.workspace.inside(script_text)
        if not node.is_file() or not script.is_file():
            raise AgentFailure("CLI_NOT_FOUND", "启动器引用的 Node 或 CLI 文件不存在")
        return node, script

    def _cli_environment(self) -> dict[str, str]:
        import os
        # env.cmd 由用户现有 CLI 安装提供，包含认证配置路径；只在内存接收。
        env_file = self.workspace.inside(".tools/bailian/env.cmd")
        if not env_file.is_file():
            raise AgentFailure("CLI_CONFIG_NOT_FOUND", "现有百炼 CLI 环境配置不存在")
        # 路径进入 cmd 的双引号环境，拒绝特殊字符；提示词绝不经过 cmd。
        if any(c in str(env_file) for c in '"%&|<>^!\r\n'):
            raise AgentFailure("UNSUPPORTED_PATH", "CLI 配置路径含不支持的命令行字符")
        comspec = os.environ.get("COMSPEC", r"C:\Windows\System32\cmd.exe")
        if any(c in comspec for c in '"%&|<>^!\r\n'):
            raise AgentFailure("CLI_CONFIG_FAILED", "Windows 命令解释器路径无效")
        # cmd.exe 不遵守普通 Windows 程序的反斜杠转义规则。
        # 此处命令串只有已验证的固定本地路径，不接收图片、提示词或模型输出。
        command = f'"{comspec}" /d /s /c "call "{env_file}" >nul && set"'
        result = subprocess.run(command,
                                cwd=self.workspace.root, capture_output=True,
                                encoding="utf-8", errors="replace", timeout=10, check=False)
        if result.returncode:
            raise AgentFailure("CLI_CONFIG_FAILED", "无法加载现有 CLI 环境配置")
        environment = dict(os.environ)
        for line in result.stdout.splitlines():
            key, separator, value = line.partition("=")
            if separator and key and not key.startswith("="):
                environment[key] = value
        return environment


class ReplayProvider:
    """回放必须绑定原图片、模型和响应 ID；不能冒充本次真实推理。"""

    mode = "replay"

    def __init__(self, workspace: Workspace, response: Path, metadata: Path):
        self.workspace = workspace
        self.response = workspace.inside(response)
        self.metadata = workspace.inside(metadata)

    def describe(self, image: Path, prompt: ChatPromptValue) -> ProviderReply:
        raw = json.loads(self.response.read_text(encoding="utf-8-sig"))
        meta = json.loads(self.metadata.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict) or not isinstance(meta, dict):
            raise AgentFailure("REPLAY_MISMATCH", "历史响应和调用元数据必须为 JSON 对象")
        if (meta.get("input_images") != 1
                or self.workspace.inside(meta["image"]) != image.resolve()
                or meta["image_sha256"] != hashlib.sha256(image.read_bytes()).hexdigest()
                or meta["request_id"] != raw.get("id") or meta["model"] != raw.get("model")):
            raise AgentFailure("REPLAY_MISMATCH", "历史响应、图片与调用元数据不匹配")
        return read_completion(raw, datetime.fromtimestamp(self.response.stat().st_mtime, UTC))
