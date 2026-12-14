"""唯一主对话入口、局部协作及 LangGraph 补问恢复。"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, NotRequired, TypedDict

from fridge_bridge.business import ContextResult
from fridge_bridge.contracts import DTO, ErrorBody
from fridge_bridge.runtime import EntryResponse, PlannerRequest
from langchain_core.runnables import Runnable
from langgraph.errors import GraphBubbleUp
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from pydantic import Field, JsonValue, model_validator

from fridge_agents.orchestration.graph import _response
from fridge_agents.orchestration.meal import RunScope
from fridge_agents.orchestration.review import ProposalOutcome
from fridge_agents.orchestration.tools import PlanningResult

Route = Literal["health", "meal", "query"]


class MainInput(DTO):
    request: PlannerRequest
    scope: RunScope
    route: Literal["auto", "health", "meal", "query", "composite"] = "auto"
    context: ContextResult | None = None
    conditions: dict[str, JsonValue] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_scope(self):
        if self.scope.task_id != self.request.task_id:
            raise ValueError("主入口任务作用域不匹配")
        if self.context is not None and self.context.context_id != self.request.context_id:
            raise ValueError("主入口上下文不匹配")
        return self


class RouteDecision(DTO):
    routes: list[Route] = Field(min_length=1, max_length=3)

    @model_validator(mode="after")
    def distinct(self):
        if len(set(self.routes)) != len(self.routes):
            raise ValueError("同一分支在局部协作中只能安排一次")
        return self


class MainReply(DTO):
    request: PlannerRequest
    scope: RunScope
    conditions: dict[str, JsonValue] | None = None

    def validate_history(self, receipts: dict[str, dict]):
        if self.request.request_id in receipts or any(
            item["input"]["request"]["invocation_id"] == self.request.invocation_id
            for item in receipts.values()
        ):
            raise ValueError("TASK_INPUT_CONFLICT")

    def validate_against(self, value: MainInput):
        old, new = value.request, self.request
        if (self.scope.household_id, self.scope.task_id, new.task_id, new.thread_id, new.route_id) != (
            value.scope.household_id,
            value.scope.task_id,
            old.task_id,
            old.thread_id,
            old.route_id,
        ):
            raise ValueError("补答不属于当前家庭、任务或会话")
        if (
            new.reply_to_request_id != old.request_id
            or self.scope.input_version != value.scope.input_version + 1
        ):
            raise ValueError("补答不属于当前等待回合或输入版本")
        if new.request_id == old.request_id or new.invocation_id == old.invocation_id:
            raise ValueError("新补答需要独立的回合及调用标识")


def _merge_conditions(old: dict, new: dict) -> dict:
    merged = {**old, **new}
    for key, value in new.items():
        if isinstance(value, dict) and isinstance(old.get(key), dict):
            merged[key] = {**old[key], **value}
    return merged


def _missing_supervisor(value: MainInput) -> RouteDecision:
    if value.route == "auto":
        raise ValueError("SUPERVISOR_REQUIRED")
    if value.route == "composite":
        return RouteDecision(routes=["meal", "health"])
    return RouteDecision(routes=[value.route])


@dataclass(frozen=True)
class PlanningBranch:
    result: PlanningResult
    snapshot: dict


@dataclass(frozen=True)
class MainServices:
    router: Callable[[MainInput], RouteDecision] = _missing_supervisor
    query_handler: Callable[[MainInput], PlanningResult] | None = None
    # ③ 需要授权画像：主图自己不去读 T01，由装配端注入读取器；读到就替调用方补上 context。
    read_context: Callable[[MainInput], ContextResult | None] | None = None
    # 后处理图须独立保存和复核每个草稿，其结果留在 proposal_results。
    proposal_graph: Runnable | None = None
    # ③④适配只返回 JSON 和决策；主图独占 interrupt / Command。
    planning: Callable[[MainInput, Route, dict], PlanningBranch] | None = None
    # 复合请求按分支拆分原话：③ 只拿画像子句，④ 只拿用餐子句，避免混合语句被判证据不足。
    split_query: Callable[[str, str], str] | None = None


class MainState(TypedDict):
    input: MainInput
    routes: NotRequired[list[Route]]
    pending_routes: NotRequired[list[Route]]
    user_turns: NotRequired[list[str]]
    result: NotRequired[PlanningResult]
    results: NotRequired[dict[str, PlanningResult]]
    proposal_results: NotRequired[dict[str, dict]]
    response: NotRequired[EntryResponse | None]
    last_reply: NotRequired[dict | None]
    round_receipts: NotRequired[dict[str, dict]]
    planning_state: NotRequired[dict]
    # 会话级当次条件：跨 task / 跨分支（餐饮↔查询）都要保留，写进 checkpoint。
    session_conditions: NotRequired[dict]
    route_requests: NotRequired[dict[str, PlannerRequest]]
    # 问答清单：一个分支一项，问答未结束前主管不开始下一项。
    todos: NotRequired[list[dict]]
    current_route: NotRequired[str | None]
    waiting_route: NotRequired[str | None]


def _log_branch_failure(route: str, query: str, exc: Exception) -> None:
    """把分支异常与原始异常写进调试文件（默认 /tmp/branch-errors.log）。"""
    import logging
    import os
    import traceback

    path = os.environ.get("AGENTFRIDGE_BRANCH_DEBUG_LOG", "/tmp/branch-errors.log")
    try:
        with open(path, "a", encoding="utf-8") as log:
            log.write(f"route={route} query={query[:200]!r}\n")
            log.write(f"{type(exc).__name__}: {exc}\n")
            traceback.print_exc(file=log)
            log.write("\n")
    except OSError:
        pass
    # 落盘失败时至少让平台日志带上原始异常，否则线上只剩一个 BRANCH_FAILED。
    logging.getLogger("fridge_agents.orchestration").exception(
        "分支失败 route=%s: %s", route, type(exc).__name__
    )


def _record_response(state: MainState, response: EntryResponse):
    """在产生本轮响应的同一 checkpoint 保存输入与回执。"""
    value = state["input"]
    receipt = {
        "input": value.model_dump(mode="json"),
        "reply": state.get("last_reply"),
        "response": response.model_dump(mode="json"),
    }
    return {
        "response": response,
        "round_receipts": {**state.get("round_receipts", {}), value.request.request_id: receipt},
    }


def build_main_graph(services: MainServices | None = None) -> StateGraph[MainState]:
    """③④ 走 `services.planning`，① ② ⑤ 的工具位不参与主图，因此不再接收 tools。"""
    services = services or MainServices()

    def _todos(routes):
        """问答清单：一项一个分支，状态 pending / in_progress / waiting / done / blocked。"""
        return [
            {"id": f"t{index + 1}", "route": route, "status": "pending", "question": None}
            for index, route in enumerate(routes)
        ]

    def _next_todo(state):
        """先续接正在进行的问答，再按顺序做下一项：主管不能在问答未结束时插队。"""
        for todo in state.get("todos", []):
            if todo["status"] in {"in_progress", "waiting"}:
                return todo
        for todo in state.get("todos", []):
            if todo["status"] == "pending":
                return todo
        return None

    def _mark(state, route, status, question=None):
        return [
            {**todo, "status": status, "question": question}
            if todo["route"] == route
            else todo
            for todo in state.get("todos", [])
        ]

    def initialize(state: MainState):
        value = MainInput.model_validate(state["input"])
        parsed = {}
        session = (
            dict(state.get("session_conditions", {}))
            if value.request.reply_to_request_id is not None
            else {}
        )
        if parsed:
            session = _merge_conditions(session, parsed)
        if value.conditions:
            session = _merge_conditions(session, value.conditions)
        if session:
            value = value.model_copy(update={"conditions": session})
        routes = RouteDecision.model_validate(services.router(value)).routes
        return {
            "input": value,
            "session_conditions": session,
            "routes": routes,
            "pending_routes": routes,
            "todos": _todos(routes),
            "current_route": None,
            "waiting_route": None,
            "user_turns": [value.request.query],
            "last_reply": None,
            "results": {},
            "proposal_results": {},
            "response": None,
            "round_receipts": {},
            "planning_state": {},
            "route_requests": {},
        }

    def run_branch(state: MainState):
        value = state["input"]
        todo = _next_todo(state)
        if todo is None:
            raise ValueError("TODO_EMPTY")
        route = todo["route"]
        # 异常路径也要用 effective 记录分支请求：先放安全默认，避免二次抛错。
        effective = PlannerRequest.model_validate(value.request.model_dump())
        try:
            if route in {"health", "meal"} and services.planning is not None:
                branch = services.planning(value, route, state.get("planning_state", {}))
                return {
                    "result": PlanningResult.model_validate(branch.result),
                    "planning_state": branch.snapshot,
                    "current_route": route,
                    "pending_routes": [route],
                    "todos": _mark(state, route, "in_progress"),
                }
            effective = PlannerRequest.model_validate(
                {
                    **value.request.model_dump(),
                    "query": "\n".join(state["user_turns"]),
                }
            )
            if route == "query":
                if services.query_handler is None:
                    result = PlanningResult(
                        reply="你想查询冰箱内容、修改饮食设置，还是安排一顿饭？",
                        missing_fields=["intent"],
                    )
                else:
                    result = services.query_handler(value.model_copy(update={"request": effective}))
            else:
                # ③④ 只经 services.planning（上方已返回）；未装配或未知分支如实拒绝，
                # 不再回落到已删除的工具位，避免 getattr 抛 AttributeError。
                result = PlanningResult(
                    error=ErrorBody(code="CONTRACT_NOT_ENABLED", message="该分支未装配")
                )
            result = PlanningResult.model_validate(result)
        except GraphBubbleUp:
            raise
        except Exception as exc:
            # 分支异常原本只剩一个 BRANCH_FAILED，平台侧看不到原因；落盘便于定位。
            _log_branch_failure(route, value.request.query, exc)
            result = PlanningResult(
                error=ErrorBody(
                    code="BRANCH_FAILED",
                    message="当前分支调用或结果校验失败",
                    # 只带异常类型与首行信息，便于定位；不把堆栈透给用户。
                    details={"route": route, "type": type(exc).__name__, "reason": str(exc)[:200]},
                )
            )
        return {
            "result": result,
            "route_requests": {**state.get("route_requests", {}), route: effective},
            "current_route": route,
            "pending_routes": [route],
            "todos": _mark(state, route, "in_progress"),
        }

    def collect(state: MainState):
        result, value = state["result"], state["input"]
        route = state.get("current_route") or state["pending_routes"][0]
        results = {**state["results"], route: result}
        # collect 一定会执行完（不像 interrupt 节点要等 resume），
        # 在这里把本轮条件写进会话状态，多轮累计才不会被中断吞掉。
        session = {
            **state.get("session_conditions", {}),
            **(value.conditions or {}),
        }
        if result.missing_fields:
            response = _response(value.request, reply=result.reply, missing_fields=result.missing_fields)
            return {
                **_record_response(
                    state,
                    EntryResponse(
                        **response.model_dump(), domain=route, stage="waiting_user"
                    ),
                ),
                "session_conditions": session,
                "todos": _mark(state, route, "waiting", result.reply),
                "waiting_route": route,
            }
        return {
            "results": results,
            "session_conditions": session,
            "pending_routes": [],
            "todos": _mark(state, route, "blocked" if result.error else "done"),
            "waiting_route": None,
        }

    def continue_after_collect(state: MainState):
        if state["result"].missing_fields:
            return "wait_for_reply"
        if state["result"].error is not None:
            return "finish"
        return "run_branch" if _next_todo(state) is not None else "process_proposals"

    def wait_for_reply(state: MainState):
        value = state["input"]
        route = state.get("waiting_route") or state.get("current_route")
        payload = {
            "task_id": value.request.task_id,
            "reply_to_request_id": value.request.request_id,
            "input_version": value.scope.input_version,
            "reply": state["result"].reply,
            "missing_fields": state["result"].missing_fields,
            "route": route,
        }
        reply = MainReply.model_validate(interrupt(payload))
        reply.validate_history(state.get("round_receipts", {}))
        reply.validate_against(value)
        updated = MainInput(
            request=reply.request,
            scope=reply.scope,
            # 补答只续接当前问答项，不回到主管重新分流。
            route=route or value.route,
            context=None,
            conditions={
                **state.get("session_conditions", {}),
                **value.conditions,
                **(reply.conditions or {}),
            },
        )
        todos = _mark(state, route, "in_progress") if route else state.get("todos", [])
        routes = state["routes"]
        pending = [route] if route else routes
        if state["result"].missing_fields == ["intent"]:
            # 意图不明时由主管重新分流，不再钉住原分支。
            updated = updated.model_copy(update={"route": "auto"})
            routes = RouteDecision.model_validate(services.router(updated)).routes
            todos = _todos(routes)
            pending = routes
            route = None
        else:
            # 输入版本推进后，其它分支的旧结果不再适用：整份清单重新跑，问答项继续在前。
            todos = [
                {**todo, "status": "in_progress" if todo["route"] == route else "pending"}
                for todo in todos
            ]
        return {
            "input": updated,
            "session_conditions": {
                **state.get("session_conditions", {}),
                **(updated.conditions or {}),
            },
            "last_reply": reply.model_dump(mode="json"),
            "pending_routes": pending,
            "routes": routes,
            "todos": todos,
            "current_route": route,
            "waiting_route": None,
            "results": {},
            "proposal_results": {},
            "route_requests": {},
            "user_turns": [*state["user_turns"], reply.request.query],
            "response": None,
        }

    def process_proposals(state: MainState):
        processed = {}
        route_requests = state.get("route_requests", {})
        if services.proposal_graph is not None:
            for route, result in state["results"].items():
                if result.proposal is not None:
                    try:
                        response = services.proposal_graph.invoke(
                            {
                                "input": {
                                    # 复合请求里 ③/④ 各自用的是拆分后的原话，复核必须绑定同一份。
                                    "request": route_requests.get(
                                        route, state["input"].request
                                    ),
                                    "scope": state["input"].scope,
                                    "proposal": result.proposal,
                                }
                            }
                        )
                        outcome = ProposalOutcome.model_validate(response["outcome"])
                    except GraphBubbleUp:
                        raise
                    except Exception as exc:
                        import os
                        import traceback

                        path = os.environ.get("AGENTFRIDGE_REVIEW_DEBUG_LOG")
                        if path:
                            try:
                                with open(path, "a", encoding="utf-8") as log:
                                    log.write(f"proposal_graph route={route}\n")
                                    traceback.print_exc(file=log)
                                    log.write("\n")
                            except OSError:
                                pass
                        outcome = ProposalOutcome(
                            error=ErrorBody(
                                code="PROPOSAL_PROCESSING_FAILED",
                                message="草稿后处理未完成",
                            )
                        )
                    processed[route] = {"outcome": outcome}
        return {"proposal_results": processed}

    def finish(state: MainState):
        value = state["input"]
        failures = [result.error for result in state["results"].values() if result.error is not None]
        outcomes = [
            ProposalOutcome.model_validate(item["outcome"]) for item in state["proposal_results"].values()
        ]
        failures.extend(item.error for item in outcomes if item.error is not None)
        if failures:
            response = _response(value.request, error=failures[0])
        else:
            replies = [result.reply for result in state["results"].values() if result.reply]
            response = _response(value.request, reply="\n".join(replies) or "本轮处理完成。")
        output = EntryResponse(
            **response.model_dump(), domain="main", stage="failed" if failures else "complete"
        )
        if not failures and any(result.proposal is not None for result in state["results"].values()):
            # 选项级问题由 approved 集合裁剪，不阻断整份提案；只有整份级问题才 blocked。
            passed = bool(outcomes) and all(
                item.ready
                and not any(
                    issue.severity in {"hard", "missing"}
                    and not (issue.field or "").startswith("payload.options.")
                    for issue in item.issues
                )
                for item in outcomes
            )
            output.stage = "reviewed" if passed else "draft"
            output.review_status = "passed" if passed else "blocked"
            # 复合请求会同时保存多份草稿：回执只带一个引用时取首个已保存草稿，
            # 其余草稿同样已落库并可经 W10 读取。
            saved = [item.saved for item in outcomes if item.saved is not None]
            # 未通过复核的草稿绝不带引用出站：回执里没有 result_ref，前端就不会出卡片。
            if saved and output.stage == "reviewed":
                output.result_ref = saved[0].result_ref
            if output.stage != "reviewed":
                # 内部复核详情留在证据中；用户只看到去重后的短原因和下一步。
                reason_by_code = {
                    "OPTION_INGREDIENT_UNAVAILABLE": "现有食材不够",
                    "SEMANTIC_REJECTED": "菜品和本次要求不够匹配",
                    "REVIEW_RECOMMENDATION_REJECTED": "推荐项未满足确认条件",
                }
                reasons = list(
                    dict.fromkeys(
                        reason_by_code.get(issue.code, "方案还不满足本次条件")
                        for item in outcomes
                        for issue in item.issues
                    )
                )[:2]
                reason_text = f"（{'、'.join(reasons)}）" if reasons else ""
                output.reply = (
                    f"这次没有合适方案{reason_text}，可以补充食材或放宽条件，我再重新推荐。"
                )
        return _record_response(state, output)

    graph = StateGraph(MainState)
    for name, node in (
        ("initialize", initialize),
        ("run_branch", run_branch),
        ("collect", collect),
        ("wait_for_reply", wait_for_reply),
        ("process_proposals", process_proposals),
        ("finish", finish),
    ):
        graph.add_node(name, node)
    graph.add_edge(START, "initialize")
    graph.add_edge("initialize", "run_branch")
    graph.add_edge("run_branch", "collect")
    graph.add_conditional_edges(
        "collect",
        continue_after_collect,
        {name: name for name in ("wait_for_reply", "run_branch", "process_proposals", "finish")},
    )
    graph.add_edge("wait_for_reply", "run_branch")
    graph.add_edge("process_proposals", "finish")
    graph.add_edge("finish", END)
    return graph
