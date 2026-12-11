"""OpenTelemetry 上报：未配置端点时完全不启用，业务行为不变。

平台控制台（调用链/模型分析/Trace）只统计运行时自己上报的 span；我们的模型
调用是直连厂商 API 的 httpx 请求，平台看不到，所以要自己埋点：
- 每次入口调用一个 `agent.entry.<entry>` span；
- 每次模型调用一个 `gen_ai.chat` span，并把 `usage` 的 token 数写进
  `gen_ai.usage.input_tokens` / `gen_ai.usage.output_tokens`（OTel GenAI 语义）。

环境变量（都只在服务器私有 env 文件里，仓库不保存值）：
- `AF_OTEL_ENDPOINT`  OTLP/HTTP traces 端点；为空即关闭；
- `AF_OTEL_HEADERS`   可选，`k1=v1,k2=v2` 形式的请求头（放 APM Token）；
- `AF_OTEL_SERVICE_NAME` 默认 `agentfridge`。
"""

import logging
import os
from contextlib import contextmanager

logger = logging.getLogger(__name__)

_ENABLED = False
_TRACER = None


def enabled() -> bool:
    return _ENABLED


def _headers(raw: str) -> dict[str, str]:
    headers: dict[str, str] = {}
    for part in (raw or "").split(","):
        name, separator, value = part.partition("=")
        if separator and name.strip():
            headers[name.strip()] = value.strip()
    return headers


def setup(service_name: str | None = None) -> bool:
    """按环境变量装配 OTLP 上报；失败只记日志，不影响运行时启动。"""
    global _ENABLED, _TRACER
    if _ENABLED:
        return True
    endpoint = os.environ.get("AF_OTEL_ENDPOINT", "").strip()
    if not endpoint:
        return False
    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        provider = TracerProvider(
            resource=Resource.create(
                {
                    "service.name": service_name
                    or os.environ.get("AF_OTEL_SERVICE_NAME", "agentfridge")
                }
            )
        )
        provider.add_span_processor(
            BatchSpanProcessor(
                OTLPSpanExporter(
                    endpoint=endpoint,
                    headers=_headers(os.environ.get("AF_OTEL_HEADERS", "")) or None,
                    timeout=10,
                )
            )
        )
        trace.set_tracer_provider(provider)
        _TRACER = trace.get_tracer("fridge_agents")
        _ENABLED = True
        logger.info("otel_enabled endpoint=%s", endpoint.split("?")[0])
        return True
    except Exception as exc:  # noqa: BLE001 -- 观测失败不能拖垮业务进程
        logger.warning("otel_setup_failed %s: %s", type(exc).__name__, exc)
        return False


@contextmanager
def span(name: str, **attributes):
    """未启用时退化为空上下文。"""
    if not _ENABLED or _TRACER is None:
        yield None
        return
    with _TRACER.start_as_current_span(name) as current:
        for key, value in attributes.items():
            if value is None:
                continue
            try:
                current.set_attribute(key, value)
            except Exception:  # noqa: BLE001
                pass
        yield current


@contextmanager
def entry_span(entry: str, *, request_id: str | None = None, task_id: str | None = None):
    with span(
        f"agent.entry.{entry}",
        **{
            "gen_ai.operation.name": entry,
            "agent.entry": entry,
            "agent.request_id": request_id,
            "agent.task_id": task_id,
        },
    ) as current:
        yield current


def record_usage(current, *, model: str, system: str, usage: dict | None) -> None:
    """把一次模型调用的 token 用量写进当前 span。"""
    if current is None:
        return
    try:
        current.set_attribute("gen_ai.system", system)
        current.set_attribute("gen_ai.request.model", model)
        if isinstance(usage, dict):
            prompt = usage.get("prompt_tokens") or usage.get("input_tokens")
            completion = usage.get("completion_tokens") or usage.get("output_tokens")
            if isinstance(prompt, int):
                current.set_attribute("gen_ai.usage.input_tokens", prompt)
            if isinstance(completion, int):
                current.set_attribute("gen_ai.usage.output_tokens", completion)
            total = usage.get("total_tokens")
            if isinstance(total, int):
                current.set_attribute("gen_ai.usage.total_tokens", total)
    except Exception:  # noqa: BLE001
        pass


@contextmanager
def model_span(model: str, system: str):
    with span(
        "gen_ai.chat",
        **{"gen_ai.operation.name": "chat", "gen_ai.system": system, "gen_ai.request.model": model},
    ) as current:
        yield current
