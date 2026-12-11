"""部署配置：只从环境变量读取，缺失即启动失败，不回落到猜测值。"""

import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from fridge_agents.deploy.media import MediaPolicy

DEFAULT_CATALOG = "data/nutrition/fridge-common.catalog.json"
DEFAULT_MEDIA_DIR = ".local/media"
DEFAULT_MEDIA_HOSTS = "myhuaweicloud.com"
DEFAULT_MODEL = "qwen3.8-flash"

_PLACEHOLDER_HINT = "（见 apps/agents/README.md 的部署章节）"

# 开关只认明确的真假取值：拼错的值不能悄悄变成"已开启"或"保持关闭"。
_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
_FALSE_VALUES = frozenset({"0", "false", "no", "off"})

# T07 写回的提案绑定与 MCP 端点写在同一个 JSON 里，不与业务工具端点混用。
NIGHT_COMMIT_TARGET = "AGENTFRIDGE_NIGHT_COMMIT_TARGET"
NIGHT_COMMIT_REQUIRED_TEXT = (
    "result_ref",
    "payload_hash",
    "mcp_endpoint",
    "mcp_token",
    "mcp_protocol_version",
)
NIGHT_COMMIT_KEYS = (*NIGHT_COMMIT_REQUIRED_TEXT, "expected_proposal_version", "mcp_timeout")
_HASH_PATTERN = re.compile(r"[0-9a-f]{64}")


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


def _flag(env: Mapping[str, str], name: str) -> bool:
    """显式开关：缺省为关，非真非假的值在启动阶段失败。"""
    raw = _optional(env, name)
    if raw is None:
        return False
    lowered = raw.lower()
    if lowered in _TRUE_VALUES:
        return True
    if lowered in _FALSE_VALUES:
        return False
    raise SettingsError(f"{name} 只能是 1/0（或 true/false、yes/no、on/off），收到 {raw!r}")


def _night_commit_target(env: Mapping[str, str]) -> dict[str, object]:
    """解析 T07 写回绑定；缺键、多余键或类型不符都在启动阶段失败。

    写回必须齐全才能装配：``result_ref``/``expected_proposal_version``/
    ``payload_hash`` 是复核过的提案绑定，``mcp_*`` 是 T07 的 MCP 端点与令牌。
    少任何一项都返回空映射，由工厂保持 ``commit_night=None``。
    """
    raw = _optional(env, NIGHT_COMMIT_TARGET)
    if raw is None:
        return {}
    try:
        value = json.loads(raw)
    except ValueError as exc:
        raise SettingsError(f"{NIGHT_COMMIT_TARGET} 必须是 JSON 对象，收到 {raw!r}") from exc
    if not isinstance(value, dict):
        raise SettingsError(f"{NIGHT_COMMIT_TARGET} 必须是 JSON 对象")
    unknown = sorted(set(value) - set(NIGHT_COMMIT_KEYS))
    if unknown:
        raise SettingsError(f"{NIGHT_COMMIT_TARGET} 含未知字段：" + "、".join(unknown))
    for name in NIGHT_COMMIT_REQUIRED_TEXT:
        item = value.get(name)
        if not isinstance(item, str) or _blank(item):
            raise SettingsError(
                f"{NIGHT_COMMIT_TARGET} 缺少 {name}（T07 写回需要提案绑定与 MCP 端点齐备）"
            )
    payload_hash = str(value["payload_hash"]).strip()
    if not _HASH_PATTERN.fullmatch(payload_hash):
        raise SettingsError(f"{NIGHT_COMMIT_TARGET} 的 payload_hash 必须是 64 位小写十六进制")
    version = value.get("expected_proposal_version")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise SettingsError(f"{NIGHT_COMMIT_TARGET} 的 expected_proposal_version 必须是正整数")
    timeout = value.get("mcp_timeout", 120.0)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
        raise SettingsError(f"{NIGHT_COMMIT_TARGET} 的 mcp_timeout 必须是正数")
    return {
        "result_ref": str(value["result_ref"]).strip(),
        "expected_proposal_version": version,
        "payload_hash": payload_hash,
        "mcp_endpoint": str(value["mcp_endpoint"]).strip(),
        "mcp_token": str(value["mcp_token"]).strip(),
        "mcp_protocol_version": str(value["mcp_protocol_version"]).strip(),
        "mcp_timeout": float(timeout),
    }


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
    default_identity: str | None = None
    mcp: McpSettings | None = None
    # 独立复核身份走单独 grant：T05 只能由 reviewer 角色的凭据调用。
    review_mcp: McpSettings | None = None
    # 夜间写回身份：night 角色 grant（T02/T04/T07），与 planner 的凭据分开。
    night_mcp: McpSettings | None = None
    rag: RagSettings | None = None
    meal_services: str | None = None
    planning_services: str | None = None
    night_adapter: str | None = None
    registry_factory: str | None = None
    dev_registry: str | None = None
    # ③⑤ 只在显式开关打开时装配；缺省保持 CONTRACT_NOT_ENABLED。
    health_enabled: bool = False
    night_enabled: bool = False
    # 普通查询默认装配，只有显式写 0 才退回固定澄清句。
    query_enabled: bool = True
    night_evidence_provider: str | None = None
    night_commit_result_ref: str | None = None
    night_commit_expected_proposal_version: int | None = None
    night_commit_payload_hash: str | None = None
    night_commit_mcp_endpoint: str | None = None
    night_commit_mcp_token: str = field(default="", repr=False)
    night_commit_mcp_protocol_version: str | None = None
    night_commit_mcp_timeout: float = 120.0
    # 只提取不写回：T07 提案绑定未就绪时，用它验证 ⑤ 的提取链路而不伪造写回。
    night_commit_dryrun: bool = False
    # R01 逐事件媒体授权：后端服务端点的地址与令牌；未配置时只认静态登记表。
    media_grant_url: str | None = None
    media_service_token: str = field(default="", repr=False)
    # demo 部署没有 TLS，RAG API 走明文 HTTP；只影响营养检索的 URL 校验。
    rag_allow_http: bool = False

    @property
    def night_commit_ready(self) -> bool:
        """T07 写回的提案绑定与 MCP 端点是否齐备；不齐备就不装配写回。"""
        return (
            self.night_commit_result_ref is not None
            and self.night_commit_expected_proposal_version is not None
            and self.night_commit_payload_hash is not None
            and self.night_commit_mcp_endpoint is not None
            and bool(self.night_commit_mcp_token)
            and self.night_commit_mcp_protocol_version is not None
        )

    @property
    def entry_flags(self) -> dict[str, bool]:
        return {
            "meal": self.meal_services is not None or self.planning_services is not None,
            "health": self.health_enabled,
            "night": self.night_enabled or self.night_adapter is not None,
            "tools": self.mcp is not None,
            "proposal_review": self.mcp is not None and self.review_mcp is not None,
            "night_writeback": self.night_enabled
            and self.night_mcp is not None
            and self.review_mcp is not None,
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
                *([] if values.get("AGENTFRIDGE_MODEL_SETTINGS_URL") else ["AGENTFRIDGE_MODEL_BASE_URL", "AGENTFRIDGE_MODEL_API_KEY"]),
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

        media_grant_url = _optional(values, "AGENTFRIDGE_MEDIA_GRANT_URL")
        media_service_token = _optional(values, "AGENTFRIDGE_MEDIA_SERVICE_TOKEN") or ""
        if media_grant_url is not None and len(media_service_token) < 32:
            raise SettingsError("AGENTFRIDGE_MEDIA_GRANT_URL 需要同时配置 ≥32 字符的服务令牌")
        media_headers = (
            (("Authorization", f"Bearer {media_service_token}"),)
            if media_service_token
            else ()
        )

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

        # 复核 grant：只给 token 时沿用业务工具的端点与协议；两者都不给就不装复核。
        review_mcp = None
        review_token = _optional(values, "AGENTFRIDGE_REVIEW_MCP_TOKEN")
        if review_token is not None:
            review_endpoint = _optional(values, "AGENTFRIDGE_REVIEW_MCP_ENDPOINT") or (
                mcp.endpoint if mcp is not None else None
            )
            review_protocol = _optional(
                values, "AGENTFRIDGE_REVIEW_MCP_PROTOCOL_VERSION"
            ) or (mcp.protocol_version if mcp is not None else None)
            if review_endpoint is None or review_protocol is None:
                raise SettingsError(
                    "AGENTFRIDGE_REVIEW_MCP_TOKEN 需要同时能确定端点与协议版本"
                )
            review_mcp = McpSettings(
                endpoint=review_endpoint,
                token=review_token,
                protocol_version=review_protocol,
                timeout=_number(
                    values, "AGENTFRIDGE_REVIEW_MCP_TIMEOUT", mcp.timeout if mcp else 120.0
                ),
            )

        night_mcp = None
        night_token = _optional(values, "AGENTFRIDGE_NIGHT_MCP_TOKEN")
        if night_token is not None:
            night_endpoint = _optional(values, "AGENTFRIDGE_NIGHT_MCP_ENDPOINT") or (
                mcp.endpoint if mcp is not None else None
            )
            night_protocol = _optional(
                values, "AGENTFRIDGE_NIGHT_MCP_PROTOCOL_VERSION"
            ) or (mcp.protocol_version if mcp is not None else None)
            if night_endpoint is None or night_protocol is None:
                raise SettingsError(
                    "AGENTFRIDGE_NIGHT_MCP_TOKEN 需要同时能确定端点与协议版本"
                )
            night_mcp = McpSettings(
                endpoint=night_endpoint,
                token=night_token,
                protocol_version=night_protocol,
                timeout=_number(
                    values, "AGENTFRIDGE_NIGHT_MCP_TIMEOUT", mcp.timeout if mcp else 120.0
                ),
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

        health_enabled = _flag(values, "AGENTFRIDGE_HEALTH_ENABLED")
        night_enabled = _flag(values, "AGENTFRIDGE_NIGHT_ENABLED")
        # 普通查询默认开；写了值才走真假解析，拼错的值同样在启动阶段失败。
        query_enabled = (
            True
            if _optional(values, "AGENTFRIDGE_QUERY_ENABLED") is None
            else _flag(values, "AGENTFRIDGE_QUERY_ENABLED")
        )
        night_adapter = _optional(values, "AGENTFRIDGE_NIGHT_ADAPTER")
        if night_enabled and night_adapter is not None:
            raise SettingsError(
                "AGENTFRIDGE_NIGHT_ENABLED 与 AGENTFRIDGE_NIGHT_ADAPTER 只能选一个"
            )
        night_commit = _night_commit_target(values)
        if night_commit and not night_enabled:
            raise SettingsError(
                f"{NIGHT_COMMIT_TARGET} 需要同时设置 AGENTFRIDGE_NIGHT_ENABLED=1，否则写回不会装配"
            )

        return cls(
            workspace=workspace,
            catalog=Path(_optional(values, "AGENTFRIDGE_CATALOG") or DEFAULT_CATALOG),
            checkpoint_dir=Path(_text(values, "AGENTFRIDGE_CHECKPOINT_DIR")),
            tool_state_dir=Path(_text(values, "AGENTFRIDGE_TOOL_STATE_DIR")),
            model=ModelSettings(
                base_url=_optional(values, "AGENTFRIDGE_MODEL_BASE_URL") or "https://dashscope.aliyuncs.com/compatible-mode/v1",
                api_key=_optional(values, "AGENTFRIDGE_MODEL_API_KEY") or "",
                vision_model=_optional(values, "AGENTFRIDGE_VISION_MODEL") or DEFAULT_MODEL,
                chat_model=_optional(values, "AGENTFRIDGE_CHAT_MODEL") or DEFAULT_MODEL,
                timeout=_number(values, "AGENTFRIDGE_MODEL_TIMEOUT", 120.0),
            ),
            media=MediaPolicy(
                directory=media_dir,
                allowed_hosts=hosts,
                max_bytes=int(_number(values, "AGENTFRIDGE_MEDIA_MAX_BYTES", 5 * 1024 * 1024)),
                timeout=_number(values, "AGENTFRIDGE_MEDIA_TIMEOUT", 30.0),
                allow_http=_flag(values, "AGENTFRIDGE_MEDIA_ALLOW_HTTP"),
                headers=media_headers,
            ),
            identity_field=_text(values, "AGENTFRIDGE_IDENTITY_FIELD"),
            identity_factory=_optional(values, "AGENTFRIDGE_IDENTITY_FACTORY"),
            default_identity=_optional(values, "AGENTFRIDGE_DEFAULT_IDENTITY"),
            mcp=mcp,
            review_mcp=review_mcp,
            night_mcp=night_mcp,
            rag=rag,
            meal_services=_optional(values, "AGENTFRIDGE_MEAL_SERVICES"),
            night_adapter=night_adapter,
            planning_services=_optional(values, "AGENTFRIDGE_PLANNING_SERVICES"),
            registry_factory=registry_factory,
            dev_registry=dev_registry,
            media_grant_url=media_grant_url,
            media_service_token=media_service_token,
            rag_allow_http=_flag(values, "AGENTFRIDGE_RAG_ALLOW_HTTP"),
            health_enabled=health_enabled,
            night_enabled=night_enabled,
            night_commit_dryrun=_flag(values, "AGENTFRIDGE_NIGHT_COMMIT_DRYRUN"),
            query_enabled=query_enabled,
            night_evidence_provider=_optional(values, "AGENTFRIDGE_NIGHT_EVIDENCE_PROVIDER"),
            night_commit_result_ref=night_commit.get("result_ref"),
            night_commit_expected_proposal_version=night_commit.get("expected_proposal_version"),
            night_commit_payload_hash=night_commit.get("payload_hash"),
            night_commit_mcp_endpoint=night_commit.get("mcp_endpoint"),
            night_commit_mcp_token=night_commit.get("mcp_token", ""),
            night_commit_mcp_protocol_version=night_commit.get("mcp_protocol_version"),
            night_commit_mcp_timeout=night_commit.get("mcp_timeout", 120.0),
        )
