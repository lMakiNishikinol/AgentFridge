"""部署配置：只从环境变量读取，缺失即启动失败，不回落到猜测值。"""

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from fridge_agents.deploy.media import MediaPolicy

DEFAULT_CATALOG = "data/nutrition/fridge-common.catalog.json"
DEFAULT_MEDIA_DIR = ".local/media"
DEFAULT_MEDIA_HOSTS = "myhuaweicloud.com"
DEFAULT_MODEL = "qwen3.8-flash"

_PLACEHOLDER_HINT = "（见 apps/agents/README.md 的部署章节）"


class SettingsError(RuntimeError):
    """配置不完整或不合法：在启动阶段失败，避免运行时空指针。"""


def _blank(value: str | None) -> bool:
    return value is None or not str(value).strip()


def _require(env: Mapping[str, str], names: list[str]) -> None:
    missing = [name for name in names if _blank(env.get(name))]
    if missing:
        raise SettingsError("缺少必需环境变量：" + "、".join(missing) + _PLACEHOLDER_HINT)


def _text(env: Mapping[str, str], name: str) -> str:
    _require(env, [name])
    return str(env[name]).strip()


def _optional(env: Mapping[str, str], name: str) -> str | None:
    value = env.get(name)
    return None if _blank(value) else str(value).strip()


def _number(env: Mapping[str, str], name: str, default: float) -> float:
    raw = _optional(env, name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise SettingsError(f"{name} 必须是数字，收到 {raw!r}") from exc
    if value <= 0:
        raise SettingsError(f"{name} 必须大于 0")
    return value


@dataclass(frozen=True)
class ModelSettings:
    """模型出网配置。密钥不进 repr、不进日志。"""

    base_url: str
    api_key: str = field(repr=False)
    vision_model: str = DEFAULT_MODEL
    chat_model: str = DEFAULT_MODEL
    timeout: float = 120.0


@dataclass(frozen=True)
class McpSettings:
    endpoint: str
    token: str = field(repr=False)
    protocol_version: str
    timeout: float = 120.0


@dataclass(frozen=True)
class RagSettings:
    base_url: str
    api_token: str = field(repr=False)
    index_path: Path | None = None


@dataclass(frozen=True)
class Settings:
    workspace: Path
    catalog: Path
    checkpoint_dir: Path
    tool_state_dir: Path
    model: ModelSettings
    media: MediaPolicy
    identity_field: str
    identity_factory: str | None = None
    mcp: McpSettings | None = None
    rag: RagSettings | None = None
    meal_services: str | None = None
    planning_services: str | None = None
    night_adapter: str | None = None
    review_adapter: str | None = None
    registry_factory: str | None = None
    dev_registry: str | None = None

    @property
    def entry_flags(self) -> dict[str, bool]:
        return {
            "meal": self.meal_services is not None or self.planning_services is not None,
            "review": self.review_adapter is not None,
            "night": self.night_adapter is not None,
            "tools": self.mcp is not None,
        }

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        values = os.environ if env is None else env
        _require(
            values,
            [
                "AGENTFRIDGE_WORKSPACE",
                "AGENTFRIDGE_CHECKPOINT_DIR",
                "AGENTFRIDGE_TOOL_STATE_DIR",
                "AGENTFRIDGE_MODEL_BASE_URL",
                "AGENTFRIDGE_MODEL_API_KEY",
                "AGENTFRIDGE_IDENTITY_FIELD",
            ],
        )
        workspace = Path(_text(values, "AGENTFRIDGE_WORKSPACE"))
        media_dir = workspace / (_optional(values, "AGENTFRIDGE_MEDIA_DIR") or DEFAULT_MEDIA_DIR)
        # 识图图节点用 workspace.inside 校验图片路径，图片必须落在工作区内。
        if not media_dir.resolve().is_relative_to(workspace.resolve()):
            raise SettingsError(
                "AGENTFRIDGE_MEDIA_DIR 必须位于工作区内，否则识图节点拒绝该图片路径"
            )
        hosts = tuple(
            item.strip().lower()
            for item in (_optional(values, "AGENTFRIDGE_MEDIA_HOSTS") or DEFAULT_MEDIA_HOSTS).split(",")
            if item.strip()
        )
        if not hosts:
            raise SettingsError("AGENTFRIDGE_MEDIA_HOSTS 不能为空")

        registry_factory = _optional(values, "AGENTFRIDGE_REGISTRY_FACTORY")
        dev_registry = _optional(values, "AGENTFRIDGE_DEV_REGISTRY")
        if registry_factory is None and dev_registry is None:
            raise SettingsError(
                "必须配置 AGENTFRIDGE_REGISTRY_FACTORY（真实授权登记）"
                "或 AGENTFRIDGE_DEV_REGISTRY（仅联调，不得用于正式演示）"
            )

        mcp = None
        if _optional(values, "AGENTFRIDGE_MCP_ENDPOINT") is not None:
            _require(values, ["AGENTFRIDGE_MCP_TOKEN", "AGENTFRIDGE_MCP_PROTOCOL_VERSION"])
            mcp = McpSettings(
                endpoint=_text(values, "AGENTFRIDGE_MCP_ENDPOINT"),
                token=_text(values, "AGENTFRIDGE_MCP_TOKEN"),
                protocol_version=_text(values, "AGENTFRIDGE_MCP_PROTOCOL_VERSION"),
                timeout=_number(values, "AGENTFRIDGE_MCP_TIMEOUT", 120.0),
            )

        rag = None
        if _optional(values, "AGENTFRIDGE_RAG_URL") is not None:
            _require(values, ["RAG_API_TOKEN"])
            token = _text(values, "RAG_API_TOKEN")
            if len(token) < 32:
                raise SettingsError("RAG_API_TOKEN 至少 32 字符（与营养检索客户端校验一致）")
            index_path = _optional(values, "AGENTFRIDGE_RAG_INDEX")
            rag = RagSettings(
                base_url=_text(values, "AGENTFRIDGE_RAG_URL"),
                api_token=token,
                index_path=workspace / index_path if index_path else None,
            )

        return cls(
            workspace=workspace,
            catalog=Path(_optional(values, "AGENTFRIDGE_CATALOG") or DEFAULT_CATALOG),
            checkpoint_dir=Path(_text(values, "AGENTFRIDGE_CHECKPOINT_DIR")),
            tool_state_dir=Path(_text(values, "AGENTFRIDGE_TOOL_STATE_DIR")),
            model=ModelSettings(
                base_url=_text(values, "AGENTFRIDGE_MODEL_BASE_URL"),
                api_key=_text(values, "AGENTFRIDGE_MODEL_API_KEY"),
                vision_model=_optional(values, "AGENTFRIDGE_VISION_MODEL") or DEFAULT_MODEL,
                chat_model=_optional(values, "AGENTFRIDGE_CHAT_MODEL") or DEFAULT_MODEL,
                timeout=_number(values, "AGENTFRIDGE_MODEL_TIMEOUT", 120.0),
            ),
            media=MediaPolicy(
                directory=media_dir,
                allowed_hosts=hosts,
                max_bytes=int(_number(values, "AGENTFRIDGE_MEDIA_MAX_BYTES", 5 * 1024 * 1024)),
                timeout=_number(values, "AGENTFRIDGE_MEDIA_TIMEOUT", 30.0),
            ),
            identity_field=_text(values, "AGENTFRIDGE_IDENTITY_FIELD"),
            identity_factory=_optional(values, "AGENTFRIDGE_IDENTITY_FACTORY"),
            mcp=mcp,
            rag=rag,
            meal_services=_optional(values, "AGENTFRIDGE_MEAL_SERVICES"),
            night_adapter=_optional(values, "AGENTFRIDGE_NIGHT_ADAPTER"),
            review_adapter=_optional(values, "AGENTFRIDGE_REVIEW_ADAPTER"),
            planning_services=_optional(values, "AGENTFRIDGE_PLANNING_SERVICES"),
            registry_factory=registry_factory,
            dev_registry=dev_registry,
        )
