"""③ 家庭健康画像处理器：DeepSeek 真实模型装配与图内校验。

职责边界：

- 提取规则、原话核验与草稿装配在 `planning.health.HealthHandler`。本模块不复写这些
  规则，只负责把它们接到真实模型，并补上“模型输出与当前画像冲突”的门禁。
- provider=deepseek（OpenAI 兼容 `/chat/completions`）。地址取自 `DEEPSEEK_BASE_URL`
  （默认 `https://api.deepseek.com/v1`），模型取自 `DEEPSEEK_MODEL`（默认
  `deepseek-flash`），密钥只取自 `DEEPSEEK_API_KEY`，都不写入代码或仓库。
- 不校验“返回模型 == 请求模型”：DeepSeek 会把 `deepseek-chat` 之类的别名映射成
  `deepseek-flash`，严格相等会把正常响应判成失败。
- 模型输出必须是严格 JSON 对象并经 Pydantic（`extra="forbid"`）校验；解析或校验失败
  直接按失败回执处理，不做代码块剥离、字段补全之类的宽松兜底。
- 待答信息：主图在 `orchestration/main.py` 的 `wait_for_reply` 之后把本轮原话与之前
  的回答合并进 `PlannerRequest.query` 再调用本处理器，`reply_to_request_id` 只标记这是
  补答轮。处理器因此只读 `query` + 授权画像快照，不自行保存对话状态。

未覆盖的边界：

- 身高体重等身体自述没有公共契约字段，只能在补问中索取，不落库、不进 `HealthChanges`。
- 画像为空时 `T01` 会在 `missing_fields` 里返回 `personalized_profile`，那是数据状态，
  不是本节点没实现；不要据此判定"③未开工"。
- 运行时装配在 `deploy/factory.py::_health_handler`（`AGENTFRIDGE_HEALTH_ENABLED=1` 时注入）。
"""

import json
import os
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Protocol

import httpx
from fridge_bridge.business import ContextResult, HealthChanges, HealthPayload
from fridge_bridge.runtime import PlannerRequest
from pydantic import SecretStr

from fridge_agents import observability
from fridge_agents.errors import AgentFailure
from fridge_agents.orchestration.tools import PlanningHandler, PlanningResult
from fridge_agents.planning.health import HealthHandler
from fridge_agents.planning.models import StructuredModel

PROVIDER = "deepseek"
Chat = Callable[[str], str]

DEFAULT_BASE_URL = "https://api.deepseek.com/v1"
DEFAULT_MODEL = "deepseek-flash"
CHAT_PATH = "/chat/completions"
TEMPERATURE = 0.0
MAX_TOKENS = 8192
DEFAULT_TIMEOUT = 120.0

ENV_BASE_URL = "DEEPSEEK_BASE_URL"
ENV_MODEL = "DEEPSEEK_MODEL"
ENV_API_KEY = "DEEPSEEK_API_KEY"
ENV_TIMEOUT = "DEEPSEEK_TIMEOUT"

OUTPUT_RULE = (
    "只输出一个 JSON 对象，键与上面约定的结构完全一致；"
    "不要 Markdown 代码块、不要注释、不要额外字段、不要任何解释文字。"
)

# 明确删除或替换既有条目的说法。没有它们时，不允许用新列表悄悄删掉画像里的旧条目。
REPLACEMENT_TERMS = (
    "改为",
    "改成",
    "换为",
    "换成",
    "取消",
    "清空",
    "删除",
    "去掉",
    "不再",
    "不过敏",
)
FIELD_LABELS = {"excluded_foods": "饮食限制/忌口", "preferences": "饮食偏好"}

# 状态码决定可识别的失败；不透出提供方正文。
STATUS_ERRORS = {
    400: ("INVALID_MODEL_REQUEST", "模型参数不受支持或请求无效"),
    401: ("AUTH_FAILED", "模型认证无效或已过期"),
    402: ("QUOTA_EXCEEDED", "账号余额不足"),
    403: ("ACCESS_DENIED", "账号无权调用该模型"),
    404: ("MODEL_NOT_AVAILABLE", "模型名或接口路径不存在"),
    422: ("INVALID_MODEL_REQUEST", "模型请求参数不符合接口规范"),
    429: ("RATE_LIMITED", "调用限流或账号配额不足"),
}


class ChatClient(Protocol):
    """提示词进、纯文本出。"""

    def __call__(self, prompt: str) -> str: ...


def _secret(value) -> str:
    return value.get_secret_value() if isinstance(value, SecretStr) else str(value)


def _completion_text(response: httpx.Response) -> str:
    """解析 OpenAI 兼容响应；只校验结构完整与模型名非空。"""
    if response.status_code >= 400:
        code, message = STATUS_ERRORS.get(
            response.status_code,
            (
                ("MODEL_UPSTREAM_ERROR", "模型上游服务异常")
                if response.status_code >= 500
                else ("MODEL_HTTP_ERROR", f"模型接口返回 HTTP {response.status_code}")
            ),
        )
        raise AgentFailure(code, message)
    try:
        body = response.json()
    except ValueError as exc:
        raise AgentFailure("MODEL_API_ERROR", "模型接口响应不是有效 JSON") from exc
    try:
        if not isinstance(body, dict) or body.get("error"):
            raise ValueError("响应不是正常的对话完成对象")
        content = body["choices"][0]["message"]["content"]
        if not isinstance(content, str) or not content.strip():
            raise ValueError("模型回复为空")
        model = body.get("model")
        if not isinstance(model, str) or not model.strip():
            raise ValueError("返回缺少模型名")
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise AgentFailure("INVALID_PROVIDER_RESPONSE", "模型未返回有效的对话完成响应") from exc
    return content


class DeepSeekChat:
    """DeepSeek 的 OpenAI 兼容对话调用。密钥只放在请求头，不进 repr、不进日志。"""

    provider = PROVIDER

    def __init__(
        self,
        base_url: str,
        api_key: str | SecretStr,
        *,
        model: str = DEFAULT_MODEL,
        client: httpx.Client | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        json_mode: bool = False,
    ):
        if not isinstance(base_url, str) or not base_url.strip().startswith(
            ("http://", "https://")
        ):
            raise AgentFailure("ENDPOINT_UNSUPPORTED", "DEEPSEEK_BASE_URL 必须是 http(s) 地址")
        if not isinstance(model, str) or not model.strip():
            raise AgentFailure("INVALID_MODEL_REQUEST", "模型名不能为空")
        if api_key is None or not _secret(api_key).strip():
            raise AgentFailure("MODEL_KEY_MISSING", "缺少必需环境变量 DEEPSEEK_API_KEY")
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
            raise AgentFailure("INVALID_MODEL_REQUEST", "模型超时必须为正数")
        self.endpoint = base_url.strip().rstrip("/") + CHAT_PATH
        self.model = model.strip()
        self.timeout = float(timeout)
        self.json_mode = json_mode
        self._client = client
        self._api_key = api_key

    def __repr__(self) -> str:
        return f"DeepSeekChat(model={self.model!r}, endpoint={self.endpoint!r})"

    def __call__(self, prompt: str) -> str:
        if not isinstance(prompt, str) or not prompt.strip():
            raise AgentFailure("INVALID_MODEL_REQUEST", "画像提示词不能为空")
        body = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "temperature": TEMPERATURE,
            "max_tokens": MAX_TOKENS,
        }
        if self.json_mode:
            # 不加 json_object 时 deepseek-flash 会把整份预算烧在推理上、正文为空；
            # 纯文本回答的节点不能开，否则模型被迫输出 JSON。
            body["response_format"] = {"type": "json_object"}
        headers = {
            "Authorization": f"Bearer {_secret(self._api_key)}",
            "Content-Type": "application/json",
        }
        # deepseek-flash 偶发把 token 预算花在推理上、正文为空；重试一次即可，仍空则如实失败。
        with observability.model_span(self.model, PROVIDER) as span:
            for attempt in (1, 2):
                client = self._client or httpx.Client(timeout=self.timeout)
                try:
                    response = client.post(
                        self.endpoint, json=body, headers=headers, timeout=self.timeout
                    )
                except httpx.TimeoutException as exc:
                    raise AgentFailure("MODEL_TIMEOUT", "画像模型调用超时") from exc
                except httpx.HTTPError as exc:
                    raise AgentFailure("MODEL_HTTP_ERROR", "画像模型网络连接失败") from exc
                finally:
                    if self._client is None:
                        client.close()
                try:
                    content = _completion_text(response)
                except AgentFailure as exc:
                    if attempt == 2 or exc.detail.code != "INVALID_PROVIDER_RESPONSE":
                        raise
                else:
                    if span is not None:
                        try:
                            observability.record_usage(
                                span,
                                model=self.model,
                                system=PROVIDER,
                                usage=response.json().get("usage") or {},
                            )
                        except ValueError:
                            pass
                    return content
        raise AgentFailure("INVALID_PROVIDER_RESPONSE", "模型未返回有效的对话完成响应")


class JsonChatModel:
    """把 `(schema, instruction, data)` 变成严格校验过的 DTO；解析失败直接抛错。"""

    def __init__(self, chat: ChatClient):
        self.chat = chat

    def __call__(self, schema, instruction: str, data: dict):
        if not isinstance(instruction, str) or not instruction.strip():
            raise ValueError("缺少画像提取指令")
        prompt = (
            instruction.rstrip()
            + "\n\n"
            + OUTPUT_RULE
            + "\n\n输出结构（JSON Schema，字段名与层级照抄，不增不减）：\n"
            + json.dumps(schema.model_json_schema(), ensure_ascii=False)
            + "\n\n用户输入（JSON）：\n"
            + json.dumps(data, ensure_ascii=False)
        )
        content = self.chat(prompt)
        try:
            payload = json.loads(content)
        except (TypeError, ValueError) as exc:
            raise ValueError("模型输出不是有效 JSON") from exc
        if not isinstance(payload, dict):
            raise ValueError("模型输出必须是 JSON 对象")
        return schema.model_validate(payload)


def _env_text(env: Mapping[str, str], name: str) -> str | None:
    value = env.get(name)
    return None if value is None or not str(value).strip() else str(value).strip()


def _env_number(env: Mapping[str, str], name: str, default: float) -> float:
    raw = _env_text(env, name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise AgentFailure("INVALID_MODEL_REQUEST", f"{name} 必须是数字") from exc
    if value <= 0:
        raise AgentFailure("INVALID_MODEL_REQUEST", f"{name} 必须大于 0")
    return value


def build_chat(
    environ: Mapping[str, str] | None = None,
    *,
    client: httpx.Client | None = None,
    json_mode: bool = False,
) -> Chat:
    """按环境变量装配真实对话调用；密钥缺失即拒绝，不回落到占位值。"""
    from fridge_agents.deploy.model_connections import remote_chat
    configured = remote_chat(DeepSeekChat, json_mode=json_mode) if environ is None else None
    if configured is not None:
        return configured
    env = os.environ if environ is None else environ
    api_key = _env_text(env, ENV_API_KEY)
    if api_key is None:
        raise AgentFailure("MODEL_KEY_MISSING", f"缺少 {ENV_API_KEY}，无法调用画像模型")
    return DeepSeekChat(
        _env_text(env, ENV_BASE_URL) or DEFAULT_BASE_URL,
        SecretStr(api_key),
        model=_env_text(env, ENV_MODEL) or DEFAULT_MODEL,
        client=client,
        timeout=_env_number(env, ENV_TIMEOUT, DEFAULT_TIMEOUT),
        json_mode=json_mode,
    )


def _dropped_items(
    changes: HealthChanges, explicit: HealthChanges | None, query: str
) -> dict[str, list[str]]:
    """找出会被新列表悄悄删掉的既有条目。

    契约规定省略表示保持原值、空列表才表示明确清空，因此没有删除或替换说法时，新列表里
    缺失的旧条目必须回到用户确认，不能由模型单方面抹掉既有忌口或偏好。
    """
    if explicit is None or any(term in query for term in REPLACEMENT_TERMS):
        return {}
    dropped = {}
    for field in FIELD_LABELS:
        previous = getattr(explicit, field, None) or []
        current = getattr(changes, field, None)
        if not previous or current is None:
            continue
        missing = [item for item in previous if item not in current]
        if missing:
            dropped[field] = missing
    return dropped


def _conflict_result(dropped: dict[str, list[str]]) -> PlanningResult:
    """画像冲突只补问，不生成覆盖草稿。"""
    parts = [
        f"{FIELD_LABELS[field]}：{'、'.join(items[:10])}" for field, items in dropped.items()
    ]
    return PlanningResult(
        reply="本次变更会移除现有画像里的"
        + "；".join(parts)
        + "。请明确说明这些条目是保留、修改还是删除，确认后再生成画像草稿。",
        missing_fields=list(dropped),
    )


def build_health_handler(
    model: StructuredModel | None = None,
    *,
    chat: ChatClient | None = None,
    environ: Mapping[str, str] | None = None,
    clock: Callable[[], datetime] | None = None,
) -> PlanningHandler:
    """装配 `tools.py` 需要的③处理器；模型由调用方注入或按环境变量构造真实连接。"""
    if model is not None and chat is not None:
        raise ValueError("结构化模型与对话连接只能注入一个")
    structured = (
        model
        if model is not None
        else JsonChatModel(chat or build_chat(environ, json_mode=True))
    )
    handler = HealthHandler(structured, clock=clock or (lambda: datetime.now(UTC)))

    def plan(request: PlannerRequest, context: ContextResult | None) -> PlanningResult:
        # 提取/引用校验失败多为模型偶发输出不稳（同一原话重试一次通常可恢复）；
        # 仍失败就如实报错，不做字段兜底或删除原话。
        for attempt in (1, 2):
            result = PlanningResult.model_validate(handler(request, context))
            if result.error is None or result.error.code not in {
                "HEALTH_EXTRACTION_FAILED",
                "HEALTH_EVIDENCE_INVALID",
            }:
                break
        payload = result.proposal.payload if result.proposal is not None else None
        if not isinstance(payload, HealthPayload) or result.missing_fields or context is None:
            return result
        dropped = _dropped_items(payload.changes, context.profile.explicit, request.query)
        return _conflict_result(dropped) if dropped else result

    return plan
