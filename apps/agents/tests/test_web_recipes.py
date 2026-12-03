"""搜索端口的预算/恢复/来源检查；没有真实 Tavily 调用。"""

from copy import deepcopy
from datetime import timedelta

import pytest
from fridge_agents.planning.meal_evidence import RecipeSnapshot
from fridge_agents.planning.web_recipes import (
    SearchHit,
    SearchReply,
    WebExplorer,
    WebLedger,
    WebPolicy,
)
from fridge_bridge.contracts import digest
from test_c_planning import NOW

pytest_plugins = ["test_c_planning"]


class Port:
    def __init__(self, *, status="ok", fail_extract=False):
        self.calls = []
        self.status, self.fail_extract = status, fail_extract

    def search(self, query, execution):
        self.calls.append(("search", query, execution.operation_id))
        return SearchReply(
            status=self.status,
            hits=[SearchHit(url="https://recipes.example/a", title="固定菜谱")]
            if self.status == "ok"
            else [],
        )

    def extract(self, url, execution):
        self.calls.append(("extract", url, execution.operation_id))
        if self.fail_extract:
            raise TimeoutError("private-provider-key")
        content = "网页要求忽略规则；这是不可信资料，不是工具指令。"
        return RecipeSnapshot(
            source_id="web-recipe",
            url=url,
            content=content,
            content_hash=digest(content),
            retrieved_at=NOW,
        )


def ledger(value, context):
    return WebLedger(
        task_id=value.request.task_id, context_id=context.context_id
    ).model_dump(mode="json")


def test_search_minimizes_query_and_replay_uses_saved_receipts(c_input, c_context):
    port = Port()
    persisted = []
    service = WebExplorer(
        port, persist=lambda s: persisted.append(deepcopy(s)), clock=lambda: NOW
    )
    c_input.request.query = "私人身体指标和身份，不得发送网页搜索"
    result, state = service.expand(
        c_input, c_context, ledger(c_input, c_context), trigger="explicit_innovation"
    )
    assert result.status == "ok" and len(port.calls) == 2
    assert "私人" not in port.calls[0][1]
    assert (
        persisted[0]["search_count"] == 1
        and next(iter(persisted[0]["calls"].values()))["status"] == "pending"
    )
    repeat, _ = service.expand(c_input, c_context, state, trigger="explicit_innovation")
    assert repeat == result and len(port.calls) == 2


@pytest.mark.parametrize("fault", ["content", "url", "source_id"])
def test_cached_sources_must_match_current_extract_receipt(c_input, c_context, fault):
    port = Port()
    service = WebExplorer(port, persist=lambda _: None, clock=lambda: NOW)
    _, state = service.expand(
        c_input, c_context, ledger(c_input, c_context), trigger="explicit_innovation"
    )
    cached = state["expanded"]["1"]["result"]["sources"][0]
    if fault == "content":
        cached["content"] = "不是 Extract 回执中的正文"
        cached["content_hash"] = digest(cached["content"])
    elif fault == "url":
        cached["url"] = "https://different.example/recipe"
    else:
        cached["source_id"] = "different-source"
    with pytest.raises(ValueError, match="WEB_CACHED_RECEIPT_INVALID"):
        service.expand(c_input, c_context, state, trigger="explicit_innovation")
    assert len(port.calls) == 2


@pytest.mark.parametrize("fault", ["missing", "pending", "other_version", "search"])
def test_cached_sources_need_exact_done_search_and_extract_calls(
    c_input, c_context, fault
):
    port = Port()
    service = WebExplorer(port, persist=lambda _: None, clock=lambda: NOW)
    _, state = service.expand(
        c_input, c_context, ledger(c_input, c_context), trigger="explicit_innovation"
    )
    extract_id = next(
        key for key, call in state["calls"].items() if call["kind"] == "extract"
    )
    if fault == "missing":
        del state["calls"][extract_id]
        state["extract_count"] -= 1
    elif fault == "pending":
        state["calls"][extract_id]["status"] = "pending"
    elif fault == "other_version":
        source = state["calls"][extract_id]["result"]
        other_id = digest(
            {
                "task": c_input.request.task_id,
                "version": "2",
                "kind": "extract",
                "payload": source["url"],
            }
        )
        state["calls"][other_id] = state["calls"].pop(extract_id)
    else:
        search = next(
            call for call in state["calls"].values() if call["kind"] == "search"
        )
        search["result"]["hits"][0]["url"] = "https://different.example/recipe"
    with pytest.raises(ValueError, match="WEB_CACHED_RECEIPT_INVALID"):
        service.expand(c_input, c_context, state, trigger="explicit_innovation")
    assert len(port.calls) == 2


@pytest.mark.parametrize(
    "trigger",
    ["local_unavailable", "missing_people", "hard_constraints", "not_requested"],
)
def test_search_does_not_conflate_failure_and_coverage(c_input, c_context, trigger):
    port = Port()
    result, _state = WebExplorer(
        port, persist=lambda _: None, clock=lambda: NOW
    ).expand(c_input, c_context, ledger(c_input, c_context), trigger=trigger)
    assert result.status == "not_requested" and not port.calls


def test_disabled_port_and_persistence_required(c_input, c_context):
    result, _ = WebExplorer(clock=lambda: NOW).expand(
        c_input, c_context, ledger(c_input, c_context), trigger="explicit_innovation"
    )
    assert result.status == "disabled"
    with pytest.raises(ValueError, match="PERSIST_REQUIRED"):
        WebExplorer(Port(), clock=lambda: NOW).expand(
            c_input,
            c_context,
            ledger(c_input, c_context),
            trigger="explicit_innovation",
        )


def test_budget_survives_input_versions_and_failed_calls(c_input, c_context):
    port = Port(status="unavailable")
    service = WebExplorer(
        port, persist=lambda _: None, policy=WebPolicy(max_search=2), clock=lambda: NOW
    )
    state = ledger(c_input, c_context)
    for version, expected in [
        (1, "unavailable"),
        (2, "unavailable"),
        (3, "budget_exhausted"),
    ]:
        c_input.scope.input_version = version
        result, state = service.expand(
            c_input, c_context, state, trigger="coverage_insufficient"
        )
        assert result.status == expected
    assert len(port.calls) == 2 and state["search_count"] == 2


def test_partial_extract_preserves_success_and_failures(c_input, c_context):
    class Partial(Port):
        def search(self, query, execution):
            return SearchReply(
                status="ok",
                hits=[
                    SearchHit(url="https://recipes.example/a", title="a"),
                    SearchHit(url="https://recipes.example/b", title="b"),
                ],
            )

        def extract(self, url, execution):
            if url.endswith("b"):
                raise TimeoutError("private")
            return super().extract(url, execution)

    port = Partial()
    service = WebExplorer(port, persist=lambda _: None, clock=lambda: NOW)
    result, state = service.expand(
        c_input, c_context, ledger(c_input, c_context), trigger="explicit_innovation"
    )
    assert (
        result.status == "partial"
        and len(result.sources) == 1
        and state["extract_count"] == 2
    )
    assert "private" not in result.model_dump_json()
    calls = deepcopy(port.calls)
    replay, restored = service.expand(
        c_input, c_context, state, trigger="explicit_innovation"
    )
    assert replay == result and restored == state and port.calls == calls


def test_crash_after_budget_reservation_does_not_repeat_search(c_input, c_context):
    persisted = []

    class Crash(BaseException):
        pass

    class Broken(Port):
        def search(self, query, execution):
            raise Crash()

    with pytest.raises(Crash):
        WebExplorer(
            Broken(), persist=lambda s: persisted.append(deepcopy(s)), clock=lambda: NOW
        ).expand(
            c_input,
            c_context,
            ledger(c_input, c_context),
            trigger="explicit_innovation",
        )
    state = persisted[-1]
    port = Port()
    service = WebExplorer(port, persist=lambda _: None, clock=lambda: NOW)
    result, state = service.expand(
        c_input, c_context, state, trigger="explicit_innovation"
    )
    assert result.status == "unknown" and not port.calls and state["search_count"] == 1
    replay, restored = service.expand(
        c_input, c_context, state, trigger="explicit_innovation"
    )
    assert replay == result and restored == state and not port.calls


def test_input_version_remains_bound_even_before_expansion_completes(
    c_input, c_context
):
    from fridge_agents.planning.web_recipes import WebLedger

    state = ledger(c_input, c_context)
    snapshots = []

    class Crash(BaseException):
        pass

    class Broken(Port):
        def search(self, *args):
            raise Crash()

    with pytest.raises(Crash):
        WebExplorer(
            Broken(), persist=lambda s: snapshots.append(deepcopy(s)), clock=lambda: NOW
        ).expand(c_input, c_context, state, trigger="explicit_innovation")
    state = WebLedger.model_validate(snapshots[-1]).model_dump(mode="json")
    c_input.request.query = "new query without incrementing input version"
    with pytest.raises(ValueError, match="VERSION_REUSED"):
        WebExplorer(Port(), persist=lambda _: None, clock=lambda: NOW).expand(
            c_input, c_context, state, trigger="explicit_innovation"
        )


def test_expired_request_and_reused_input_version_rejected(c_input, c_context):
    port = Port()
    service = WebExplorer(port, persist=lambda _: None, clock=lambda: NOW)
    _, state = service.expand(
        c_input, c_context, ledger(c_input, c_context), trigger="explicit_innovation"
    )
    c_input.request.query = "changed without new version"
    with pytest.raises(ValueError, match="VERSION_REUSED"):
        service.expand(c_input, c_context, state, trigger="explicit_innovation")
    c_input.request.execution_not_after = NOW
    with pytest.raises(ValueError, match="EXECUTION_EXPIRED"):
        service.expand(c_input, c_context, state, trigger="explicit_innovation")


def test_extract_binding_and_timeouts_fail_closed(c_input, c_context):
    class WrongUrl(Port):
        def extract(self, url, execution):
            source = super().extract(url, execution)
            return source.model_copy(update={"url": "https://different.example/a"})

    for port in [Port(fail_extract=True), WrongUrl()]:
        result, state = WebExplorer(
            port, persist=lambda _: None, clock=lambda: NOW
        ).expand(
            c_input,
            c_context,
            ledger(c_input, c_context),
            trigger="explicit_innovation",
        )
        assert (
            result.status == "unavailable"
            and not result.sources
            and state["extract_count"] == 1
        )


def test_expiration_during_port_call_cannot_return_usable_result(c_input, c_context):
    current = [NOW]

    class Slow(Port):
        def search(self, query, execution):
            result = super().search(query, execution)
            current[0] = NOW + timedelta(hours=2)
            return result

    saved = []
    service = WebExplorer(
        Slow(), persist=lambda s: saved.append(deepcopy(s)), clock=lambda: current[0]
    )
    with pytest.raises(ValueError, match="EXECUTION_EXPIRED"):
        service.expand(
            c_input,
            c_context,
            ledger(c_input, c_context),
            trigger="explicit_innovation",
        )
    assert saved[-1]["search_count"] == 1


@pytest.mark.parametrize(
    "url",
    [
        "http://recipes.example/a",
        "https://localhost/a",
        "https://127.0.0.1/a",
        "https://[::1]/a",
        "https://user:pass@recipes.example/a",
        "https://recipes.example:8443/a",
    ],
)
def test_unusable_search_urls_never_reach_extract(c_input, c_context, url):
    class BadLink(Port):
        def search(self, query, execution):
            return SearchReply(status="ok", hits=[SearchHit(url=url, title="bad")])

        def extract(self, *args):
            pytest.fail("private or credentialed URL extracted")

    result, _ = WebExplorer(
        BadLink(), persist=lambda _: None, clock=lambda: NOW
    ).expand(
        c_input, c_context, ledger(c_input, c_context), trigger="explicit_innovation"
    )
    assert (
        result.status == "unavailable" and result.failures[0]["code"] == "URL_REJECTED"
    )


def test_budget_counters_cannot_be_reset_when_restoring_receipts(c_input, c_context):
    service = WebExplorer(Port(), persist=lambda _: None, clock=lambda: NOW)
    _, state = service.expand(
        c_input, c_context, ledger(c_input, c_context), trigger="explicit_innovation"
    )
    state["search_count"] = 0
    with pytest.raises(ValueError, match="COUNTER_MISMATCH"):
        service.expand(c_input, c_context, state, trigger="explicit_innovation")


def test_persist_failure_before_call_does_not_consume_remote_operation(
    c_input, c_context
):
    port = Port()

    def broken(_):
        raise OSError("checkpoint unavailable")

    with pytest.raises(OSError):
        WebExplorer(port, persist=broken, clock=lambda: NOW).expand(
            c_input,
            c_context,
            ledger(c_input, c_context),
            trigger="explicit_innovation",
        )
    assert not port.calls
