"""平台身份与业务授权：只校验、不放行；拒绝必须显式失败。

`authorize(Invocation, RequestContext) -> Invocation` 是 SDK 入口的必填回调
（见 orchestration/agentarts.py）。本模块不实现"测试放行"分支。
"""

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Protocol

from fridge_bridge.night_learning import NightComputeRequest
from pydantic import ValidationError

from fridge_agents.deploy.media import MediaFetcher
from fridge_agents.errors import AgentFailure
from fridge_agents.orchestration.transport.agentarts import Invocation

ENTRIES = frozenset({"R01", "R02", "resume", "review", "night"})
SCOPE_ENTRIES = frozenset({"R02", "review", "night"})
AUTHORIZATION_DENIED = "UNAUTHORIZED_CALLER"


@dataclass(frozen=True)
class MediaGrant:
    url: str
    sha256: str


@dataclass(frozen=True)
class Authorization:
    """一条登记：调用方可用的入口、作用域与图片授权。

    `context_id` 为 None 表示"平台已验证身份、上下文由本次调用自带"：真实业务每轮
    都新建 context，静态登记的固定 context 只适用于手工联调。
    """

    identity: str
    household_id: str
    context_id: str | None
    entries: frozenset[str]
    task_id: str | None = None
    media: Mapping[str, MediaGrant] = field(default_factory=dict)


class AuthorizationRegistry(Protocol):
    def lookup(self, identity: str) -> Authorization | None: ...


class MediaGrantSource(Protocol):
    """按 `media_ref` 返回逐事件媒体授权；未登记时返回 None。"""

    def __call__(self, media_ref: str) -> MediaGrant | None: ...


class StaticAuthorizationRegistry:
    """仅联调：登记表来自环境变量或调用方构造，重启即失效，不得用于正式演示。"""

    def __init__(self, records: Mapping[str, Mapping | Authorization]):
        self._records = {
            identity: raw if isinstance(raw, Authorization) else _record(identity, raw)
            for identity, raw in records.items()
        }
        if not self._records:
            raise ValueError("静态授权登记不能为空")

    def lookup(self, identity: str) -> Authorization | None:
        return self._records.get(identity)


def _record(identity: str, raw: Mapping) -> Authorization:
    entries = frozenset(raw.get("entries") or [])
    unknown = entries - ENTRIES
    if unknown:
        raise ValueError(f"登记 {identity} 含未知入口：{'、'.join(sorted(unknown))}")
    if not entries:
        raise ValueError(f"登记 {identity} 未声明任何入口")
    media = {
        str(ref): MediaGrant(url=str(item["url"]), sha256=str(item["sha256"]).lower())
        for ref, item in (raw.get("media") or {}).items()
    }
    return Authorization(
        identity=identity,
        household_id=str(raw["household_id"]),
        context_id=str(raw["context_id"]) if raw.get("context_id") else None,
        entries=entries,
        task_id=str(raw["task_id"]) if raw.get("task_id") else None,
        media=media,
    )


def parse_dev_registry(text: str) -> Mapping[str, Mapping]:
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ValueError("AGENTFRIDGE_DEV_REGISTRY 必须是 JSON 对象") from exc
    if not isinstance(data, dict) or not data:
        raise ValueError("AGENTFRIDGE_DEV_REGISTRY 必须是非空 JSON 对象")
    return data


def extract_identity(context, field: str, default: str | None = None) -> str:
    """只读提取平台身份；没有任何可识别身份时才失败。

    `default` 用于"平台已完成 IAM 认证、但未附带终端用户头"的调用：
    单家庭 MVP 下归到固定身份，比拒绝服务更符合当前约定。
    """
    for source in _candidates(context):
        try:
            value = source[field]
        except (KeyError, TypeError):
            continue
        if isinstance(value, str) and value.strip():
            return value.strip()
    direct = getattr(context, field, None)
    if isinstance(direct, str) and direct.strip():
        return direct.strip()
    if default and default.strip():
        return default.strip()
    raise AgentFailure(
        "PLATFORM_IDENTITY_MISSING",
        f"平台上下文缺少身份字段 {field}，且未配置 AGENTFRIDGE_DEFAULT_IDENTITY",
    )


def _candidates(context):
    """依次列出可能携带身份字段的映射。只按固定顺序查找，不猜业务字段。

    AgentArts SDK 0.1.10 的 `RequestContext` 只有 request_id／session_id／request
    三个字段，因此 `context.request.headers` 必须覆盖。
    """
    found: list[Mapping] = []

    def push(value) -> None:
        if isinstance(value, Mapping) and value not in found:
            found.append(value)

    for name in ("headers", "request_headers", "metadata", "attributes"):
        value = getattr(context, name, None)
        push(getattr(value, "headers", None))
        push(value)
    request = getattr(context, "request", None)
    if request is not None:
        push(getattr(request, "headers", None))
        push(request)
    push(context)
    if isinstance(context, Mapping):
        push(context.get("headers"))
        push(context.get("request_headers"))
        nested = context.get("request")
        if isinstance(nested, Mapping):
            push(nested.get("headers"))
    return found


def _scope_of(payload, *, entry: str) -> tuple[str, str]:
    if not isinstance(payload, Mapping):
        raise AgentFailure("INVOCATION_INVALID", f"{entry} 的 input 必须是对象")
    scope = payload.get("scope")
    request = payload.get("request")
    if not isinstance(scope, Mapping) or not isinstance(request, Mapping):
        raise AgentFailure("INVOCATION_INVALID", f"{entry} 缺少 scope 或 request")
    household_id, context_id = scope.get("household_id"), request.get("context_id")
    if not isinstance(household_id, str) or not isinstance(context_id, str):
        raise AgentFailure(
            "INVOCATION_INVALID",
            f"{entry} 的 scope.household_id 与 request.context_id 必须为字符串",
        )
    return household_id, context_id


def _check_scope(payload, record: Authorization, *, entry: str) -> None:
    household_id, context_id = _scope_of(payload, entry=entry)
    if household_id != record.household_id:
        raise AgentFailure("SCOPE_MISMATCH", "家庭作用域与本次授权不一致")
    if record.context_id is not None and context_id != record.context_id:
        raise AgentFailure("CONTEXT_MISMATCH", "授权上下文与本次调用不一致")
    if (
        record.task_id is not None
        and payload.get("request", {}).get("task_id") != record.task_id
    ):
        raise AgentFailure("SCOPE_MISMATCH", "任务标识与本次授权不一致")


def _authorize_device(
    invocation: Invocation,
    record: Authorization,
    fetcher: MediaFetcher,
    grants: "MediaGrantSource | None" = None,
) -> Invocation:
    payload = dict(invocation.input)
    request = payload.get("request")
    if not isinstance(request, Mapping):
        raise AgentFailure("INVOCATION_INVALID", "R01 缺少 request")
    images = request.get("images")
    if not isinstance(images, list) or len(images) != 1:
        raise AgentFailure("INVOCATION_INVALID", "R01 只接受单图事件")
    frame = images[0]
    if not isinstance(frame, Mapping):
        raise AgentFailure("INVOCATION_INVALID", "R01 的 images[0] 必须是对象")
    media_ref, digest = frame.get("media_ref"), frame.get("sha256")
    # 静态登记优先；逐事件媒体由 grants 向后端取授权，两者都不命中即拒绝。
    grant = record.media.get(str(media_ref))
    if grant is None and grants is not None:
        grant = grants(str(media_ref))
    if grant is None:
        raise AgentFailure("MEDIA_NOT_AUTHORIZED", "该图片不在本次授权范围内")
    if grant.sha256 != str(digest).lower():
        raise AgentFailure("MEDIA_DIGEST_MISMATCH", "授权摘要与事件声明摘要不一致")
    path = fetcher.fetch(str(media_ref), grant.url, grant.sha256)
    payload["local_images"] = {str(media_ref): str(path)}
    return Invocation(entry="R01", input=payload)


def _authorize_scope(
    invocation: Invocation, record: Authorization, fetcher: MediaFetcher
) -> Invocation:
    _check_scope(invocation.input, record, entry=invocation.entry)
    return invocation


def _authorize_night(
    invocation: Invocation, record: Authorization, fetcher: MediaFetcher
) -> Invocation:
    _check_scope(invocation.input, record, entry="night")
    raw = invocation.input["request"]
    if raw.get("contract_version") == "night-learning-1":
        try:
            request = NightComputeRequest.model_validate(raw)
        except ValidationError:
            raise AgentFailure(
                "INVOCATION_INVALID", "夜间学习 V2 请求形状错误"
            ) from None
        if (
            record.task_id is None
            or request.workset.household_id != record.household_id
            or request.workset.batch_id != request.task_id
        ):
            raise AgentFailure("SCOPE_MISMATCH", "证据工作集与授权批次不一致")
    return invocation


def _authorize_resume(
    invocation: Invocation, record: Authorization, fetcher: MediaFetcher
) -> Invocation:
    payload = invocation.input
    for key in ("original", "reply"):
        value = payload.get(key)
        if not isinstance(value, Mapping):
            raise AgentFailure("INVOCATION_INVALID", f"resume 缺少 {key}")
        _check_scope(value, record, entry=f"resume.{key}")
    return invocation


_VALIDATORS: dict[str, Callable[..., Invocation]] = {
    "R01": _authorize_device,
    "R02": _authorize_scope,
    "review": _authorize_scope,
    "night": _authorize_night,
    "resume": _authorize_resume,
}


def build_authorizer(
    registry: AuthorizationRegistry,
    fetcher: MediaFetcher,
    identity_field: str,
    *,
    identity_factory: Callable[[object], str] | None = None,
    default_identity: str | None = None,
    grants: "MediaGrantSource | None" = None,
) -> Callable[[Invocation, object], Invocation]:
    """返回 SDK 入口用的 authorize；任何未登记或越权调用都抛 AgentFailure。"""

    def authorize(invocation: Invocation, context=None) -> Invocation:
        invocation = Invocation.model_validate(invocation)
        identity = (
            identity_factory(context)
            if identity_factory is not None
            else extract_identity(context, identity_field, default_identity)
        )
        record = registry.lookup(identity)
        if record is None:
            raise AgentFailure(AUTHORIZATION_DENIED, "调用方未登记或授权已撤销")
        validator = _VALIDATORS.get(invocation.entry)
        if validator is None or invocation.entry not in record.entries:
            raise AgentFailure("ENTRY_NOT_ALLOWED", f"该身份无权调用入口 {invocation.entry}")
        if invocation.entry == "R01":
            return validator(invocation, record, fetcher, grants)
        return validator(invocation, record, fetcher)

    return authorize
