"""Tavily/Search-Extract 的窄端口与持久预算；无配置时明确 disabled。"""

from copy import deepcopy
from datetime import UTC, datetime
from ipaddress import ip_address
from typing import Literal, Protocol
from urllib.parse import urlsplit

from fridge_bridge.business import Name
from fridge_bridge.contracts import ID, digest
from langgraph.errors import GraphBubbleUp
from pydantic import Field, HttpUrl, model_validator

from fridge_agents.planning.meal_evidence import PlanningDTO as DTO
from fridge_agents.planning.meal_evidence import RecipeSnapshot


def public_recipe_url(url):
    parts = urlsplit(url)
    host = parts.hostname or ""
    if (
        parts.scheme != "https"
        or parts.username
        or parts.password
        or parts.port not in {None, 443}
    ):
        return False
    if not host or host == "localhost" or host.endswith((".localhost", ".local")):
        return False
    try:
        return ip_address(host).is_global
    except ValueError:
        return True  # 域名DNS与重定向仍由A的真实适配器验证。


class WebExecutionContext(DTO):
    task_id: ID
    context_id: ID
    input_version: int = Field(ge=1, strict=True)
    operation_id: ID
    execution_not_after: str


class SearchHit(DTO):
    url: HttpUrl
    title: Name


class SearchReply(DTO):
    status: Literal["ok", "no_hits", "unavailable"]
    hits: list[SearchHit] = Field(default_factory=list, max_length=5)


class WebRecipePort(Protocol):
    def search(self, query: str, execution: WebExecutionContext) -> SearchReply: ...
    def extract(self, url: str, execution: WebExecutionContext) -> RecipeSnapshot: ...


class WebPolicy(DTO):
    max_search: int = Field(default=2, ge=1, le=10, strict=True)
    max_extract: int = Field(default=5, ge=1, le=20, strict=True)


class WebEvidenceBatch(DTO):
    status: Literal[
        "disabled",
        "not_requested",
        "ok",
        "partial",
        "no_hits",
        "unavailable",
        "budget_exhausted",
        "unknown",
    ]
    sources: list[RecipeSnapshot] = Field(default_factory=list, max_length=20)
    failures: list[dict] = Field(default_factory=list, max_length=100)


class WebLedger(DTO):
    task_id: ID
    context_id: ID
    search_count: int = Field(default=0, ge=0, strict=True)
    extract_count: int = Field(default=0, ge=0, strict=True)
    calls: dict[str, dict] = Field(default_factory=dict, max_length=100)
    expanded: dict[str, dict] = Field(default_factory=dict, max_length=100)
    inputs: dict[str, str] = Field(default_factory=dict, max_length=100)

    @model_validator(mode="after")
    def counters_match_receipts(self):
        for kind, counter in [
            ("search", self.search_count),
            ("extract", self.extract_count),
        ]:
            if counter != sum(call.get("kind") == kind for call in self.calls.values()):
                raise ValueError("WEB_LEDGER_COUNTER_MISMATCH")
        if any(
            call.get("kind") not in {"search", "extract"}
            or call.get("status") not in {"pending", "done", "failed"}
            for call in self.calls.values()
        ):
            raise ValueError("WEB_LEDGER_RECEIPT_INVALID")
        return self


class WebExplorer:
    def __init__(
        self, port=None, *, persist=None, policy=None, clock=lambda: datetime.now(UTC)
    ):
        self.port, self.persist = port, persist
        self.policy, self.clock = policy or WebPolicy(), clock

    def expand(self, value, context, ledger, *, trigger):
        state = WebLedger.model_validate(deepcopy(ledger))
        if (state.task_id, state.context_id) != (
            value.request.task_id,
            context.context_id,
        ) or value.request.context_id != context.context_id:
            raise ValueError("WEB_SCOPE_MISMATCH")
        if value.scope.task_id != state.task_id:
            raise ValueError("WEB_TASK_MISMATCH")
        if value.request.execution_not_after <= self.clock():
            raise ValueError("EXECUTION_EXPIRED")
        if trigger not in {"explicit_innovation", "coverage_insufficient"}:
            return WebEvidenceBatch(status="not_requested"), state.model_dump(
                mode="json"
            )
        if self.port is None:
            return WebEvidenceBatch(status="disabled"), state.model_dump(mode="json")
        if self.persist is None:
            raise ValueError("WEB_LEDGER_PERSIST_REQUIRED")
        # 不发送 query、个人画像、自述、家庭身份；名称仍须来自可信授权库存。
        names = list(dict.fromkeys(lot.name for lot in context.inventory))[:8]
        query = "菜谱 制作方法 " + " ".join(names)
        signature = digest(
            {
                "version": value.scope.input_version,
                "context": context.model_dump(mode="json"),
                "trigger": trigger,
                "conditions": value.conditions,
                "query_hash": digest(value.request.query),
            }
        )
        version = str(value.scope.input_version)

        def operation_id_for(kind, payload):
            return digest(
                {
                    "task": state.task_id,
                    "version": version,
                    "kind": kind,
                    "payload": payload,
                }
            )

        if version in state.inputs and state.inputs[version] != signature:
            raise ValueError("WEB_INPUT_VERSION_REUSED")
        state.inputs[version] = signature
        if version in state.expanded:
            saved = state.expanded[version]
            if saved["input_hash"] != signature:
                raise ValueError("WEB_INPUT_VERSION_REUSED")
            cached = WebEvidenceBatch.model_validate(saved["result"])
            if any(
                source.retrieved_at > self.clock()
                or not public_recipe_url(str(source.url))
                for source in cached.sources
            ):
                raise ValueError("WEB_CACHED_SOURCE_INVALID")
            # expanded 是派生缓存；恢复时以本轮已完成的端口回执核对原文，
            # 不能仅凭缓存自己携带的 content_hash 证明曾经 Extract 过。
            expected_sources = []
            search = state.calls.get(operation_id_for("search", query[:1000]))
            if search is not None and search["status"] == "done":
                if search["kind"] != "search":
                    raise ValueError("WEB_CACHED_RECEIPT_INVALID")
                found = SearchReply.model_validate(search["result"])
                if found.status == "ok":
                    urls = dict.fromkeys(str(hit.url) for hit in found.hits)
                    for url in urls:
                        if not public_recipe_url(url):
                            continue
                        receipt = state.calls.get(operation_id_for("extract", url))
                        if receipt is None or receipt["status"] != "done":
                            continue
                        if receipt["kind"] != "extract":
                            raise ValueError("WEB_CACHED_RECEIPT_INVALID")
                        source = RecipeSnapshot.model_validate(receipt["result"])
                        if str(source.url) != url or source.retrieved_at > self.clock():
                            raise ValueError("WEB_CACHED_RECEIPT_INVALID")
                        expected_sources.append(source)
            if cached.sources != expected_sources:
                raise ValueError("WEB_CACHED_RECEIPT_INVALID")
            return cached, state.model_dump(mode="json")
        failures = []

        def save():
            self.persist(state.model_dump(mode="json"))

        def parse(kind, raw, payload):
            parsed = (
                SearchReply.model_validate(raw)
                if kind == "search"
                else RecipeSnapshot.model_validate(raw)
            )
            if kind == "extract" and (
                str(parsed.url) != payload or parsed.retrieved_at > self.clock()
            ):
                raise ValueError("EXTRACT_BINDING_INVALID")
            return parsed

        def call(kind, payload):
            operation_id = operation_id_for(kind, payload)
            if operation_id in state.calls:
                receipt = state.calls[operation_id]
                if receipt["status"] == "done":
                    return parse(kind, receipt["result"], payload).model_dump(
                        mode="json"
                    )
                failures.append(
                    {
                        "operation_id": operation_id,
                        "code": "CALL_UNKNOWN"
                        if receipt["status"] == "pending"
                        else "CALL_FAILED",
                    }
                )
                return None
            counter, maximum = (
                ("search_count", self.policy.max_search)
                if kind == "search"
                else ("extract_count", self.policy.max_extract)
            )
            if getattr(state, counter) >= maximum:
                failures.append(
                    {"operation_id": operation_id, "code": "BUDGET_EXHAUSTED"}
                )
                return None
            if value.request.execution_not_after <= self.clock():
                raise ValueError("EXECUTION_EXPIRED")
            setattr(state, counter, getattr(state, counter) + 1)
            state.calls[operation_id] = {"kind": kind, "status": "pending"}
            save()  # 先持久化预算和稳定操作ID；崩溃不能重新获得预算。
            execution = WebExecutionContext(
                task_id=state.task_id,
                context_id=state.context_id,
                input_version=value.scope.input_version,
                operation_id=operation_id,
                execution_not_after=value.request.execution_not_after.isoformat(),
            )
            try:
                raw = (
                    self.port.search(payload, execution)
                    if kind == "search"
                    else self.port.extract(payload, execution)
                )
                parsed = parse(kind, raw, payload)
            except GraphBubbleUp:
                raise
            except Exception:  # noqa: BLE001 -- 网络端口边界，只返回脱敏错误及原操作ID。
                # 提供方失败/超时是否已执行不确定，不换操作ID重发。
                failures.append(
                    {"operation_id": operation_id, "code": "PORT_UNAVAILABLE"}
                )
                state.calls[operation_id]["status"] = "failed"
                save()
                return None
            state.calls[operation_id] = {
                "kind": kind,
                "status": "done",
                "result": parsed.model_dump(mode="json"),
            }
            save()
            if value.request.execution_not_after <= self.clock():
                raise ValueError("EXECUTION_EXPIRED")
            return parsed.model_dump(mode="json")

        found = call("search", query[:1000])
        sources = []
        if found is not None:
            found = SearchReply.model_validate(found)
            if found.status == "ok":
                seen = set()
                for hit in found.hits:
                    url = str(hit.url)
                    # DNS/重定向防护仍由 A 的联网适配器执行；此处不直接发网络请求。
                    if not public_recipe_url(url):
                        failures.append({"code": "URL_REJECTED"})
                        continue
                    if url in seen:
                        continue
                    seen.add(url)
                    source = call("extract", url)
                    if source:
                        sources.append(RecipeSnapshot.model_validate(source))
            elif found.status == "unavailable":
                failures.append({"code": "SEARCH_UNAVAILABLE"})
        if len({s.source_id for s in sources}) != len(sources):
            raise ValueError("DUPLICATE_SOURCE_ID")
        if sources:
            status = "partial" if failures else "ok"
        elif any(f["code"] == "CALL_UNKNOWN" for f in failures):
            status = "unknown"
        elif any(f["code"] == "BUDGET_EXHAUSTED" for f in failures):
            status = "budget_exhausted"
        elif failures:
            status = "unavailable"
        else:
            status = "no_hits"
        result = WebEvidenceBatch(
            status=status, sources=sources, failures=failures[:100]
        )
        state.expanded[version] = {
            "input_hash": signature,
            "result": result.model_dump(mode="json"),
        }
        save()
        return result, state.model_dump(mode="json")
