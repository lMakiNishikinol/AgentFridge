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
from fridge_agents.orchestration.meal import MealInput, RetrievalPlan, RunScope
from fridge_agents.orchestration.review import ProposalOutcome
from fridge_agents.orchestration.tools import OrchestrationTools, PlanningResult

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


def select_route(value: MainInput) -> RouteDecision:
    """首版规则路由，可注入结构化模型路由替换。"""
    if value.route == "composite":
        return RouteDecision(routes=["meal", "health"])
    if value.route != "auto":
        return RouteDecision(routes=[value.route])
    query = value.request.query
    meal = any(word in query for word in ("吃什么", "菜谱", "做饭", "晚饭", "午饭", "早餐", "做一道"))
    health = any(word in query for word in ("以后", "长期", "画像", "忌口", "过敏", "偏好", "记住"))
    if meal and health:
        return RouteDecision(routes=["meal", "health"])
    if meal:
        return RouteDecision(routes=["meal"])
    if health:
        return RouteDecision(routes=["health"])
    return RouteDecision(routes=["query"])


@dataclass(frozen=True)
class PlanningBranch:
    result: PlanningResult
    snapshot: dict


@dataclass(frozen=True)
class MainServices:
    router: Callable[[MainInput], RouteDecision] = select_route
    query_handler: Callable[[MainInput], PlanningResult] | None = None
    meal_graph: Runnable | None = None
    retrieval: Callable[[MainInput], RetrievalPlan] | None = None
    # ③ 需要授权画像：主图自己不去读 T01，由装配端注入读取器；读到就替调用方补上 context。
    read_context: Callable[[MainInput], ContextResult | None] | None = None
    # 后处理图须独立保存和复核每个草稿，其结果留在 proposal_results。
    proposal_graph: Runnable | None = None
    # 新③④适配只返回 JSON 和决策；主图独占 interrupt / Command。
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
    route_requests: NotRequired[dict[str, PlannerRequest]]


def _log_branch_failure(route: str, query: str, exc: Exception) -> None:
    """把分支异常与原始异常写进调试文件（默认 /tmp/branch-errors.log）。"""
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


def build_main_graph(
    tools: OrchestrationTools, services: MainServices | None = None
) -> StateGraph[MainState]:
    services = services or MainServices()

    def initialize(state: MainState):
        value = MainInput.model_validate(state["input"])
        routes = RouteDecision.model_validate(services.router(value)).routes
        return {
            "input": value,
            "routes": routes,
            "pending_routes": routes,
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
        route = state["pending_routes"][0]
        # 异常路径也要用 effective 记录分支请求：先放安全默认，避免二次抛错。
        effective = PlannerRequest.model_validate(value.request.model_dump())
        try:
            if route in {"health", "meal"} and services.planning is not None:
                branch = services.planning(value, route, state.get("planning_state", {}))
                return {
                    "result": PlanningResult.model_validate(branch.result),
                    "planning_state": branch.snapshot,
                }
            effective = PlannerRequest.model_validate(
                {
                    **value.request.model_dump(),
                    "query": (
                        services.split_query(route, "\n".join(state["user_turns"]))
                        if services.split_query is not None and len(state["routes"]) > 1
                        else "\n".join(state["user_turns"])
                    ),
                }
            )
            if route == "meal" and services.meal_graph is not None:
                if services.retrieval is None:
                    raise ValueError("④编排需要检索依赖判定")
                # 后端只传原话：把用户明确说出的当次条件（人数/餐次/忌口）先按保守规则
                # 归一成结构化条件，显式条件优先；仍缺的才由规划节点补问。
                from fridge_agents.orchestration.reply_conditions import parse_conditions

                conditions = {
                    **parse_conditions("\n".join(state["user_turns"])),
                    **value.conditions,
                }
                meal_input = MealInput(
                    request=effective,
                    scope=value.scope,
                    conditions=conditions,
                    user_turns=state["user_turns"],
                    retrieval=services.retrieval(value),
                )
                result = services.meal_graph.invoke({"input": meal_input})["result"]
            elif route == "query":
                if services.query_handler is None:
                    result = PlanningResult(
                        reply="你想查询冰箱内容、修改饮食设置，还是安排一顿饭？",
                        missing_fields=["intent"],
                    )
                else:
                    result = services.query_handler(value.model_copy(update={"request": effective}))
            else:
                # ③ 需要授权画像快照：调用方没带 context 时由装配端注入的读取器现取一次。
                context = value.context
                if context is None and services.read_context is not None:
                    context = services.read_context(value)
                result = getattr(tools, route).invoke(
                    {"request": effective, "context": context}
                )
            result = PlanningResult.model_validate(result)
        except GraphBubbleUp:
            raise
        except Exception as exc:
            # 分支异常原本只剩一个 BRANCH_FAILED，平台侧看不到原因；落盘便于定位。
            _log_branch_failure(route, value.request.query, exc)
            result = PlanningResult(
                error=ErrorBody(code="BRANCH_FAILED", message="当前分支调用或结果校验失败")
            )
        return {
            "result": result,
            "route_requests": {**state.get("route_requests", {}), route: effective},
        }

    def collect(state: MainState):
        result, value = state["result"], state["input"]
        route = state["pending_routes"][0]
        results = {**state["results"], route: result}
        if result.missing_fields:
            response = _response(value.request, reply=result.reply, missing_fields=result.missing_fields)
            return _record_response(
                state, EntryResponse(**response.model_dump(), domain=route, stage="waiting_user")
            )
        return {"results": results, "pending_routes": state["pending_routes"][1:]}

    def continue_after_collect(state: MainState):
        if state["result"].missing_fields:
            return "wait_for_reply"
        if state["result"].error is not None:
            return "finish"
        return "run_branch" if state["pending_routes"] else "process_proposals"

    def wait_for_reply(state: MainState):
        value = state["input"]
        payload = {
            "task_id": value.request.task_id,
            "reply_to_request_id": value.request.request_id,
            "input_version": value.scope.input_version,
            "reply": state["result"].reply,
            "missing_fields": state["result"].missing_fields,
        }
        reply = MainReply.model_validate(interrupt(payload))
        reply.validate_history(state.get("round_receipts", {}))
        reply.validate_against(value)
        updated = MainInput(
            request=reply.request,
            scope=reply.scope,
            route=value.route,
            context=None,
            conditions={**value.conditions, **(reply.conditions or {})},
        )
        # 补答推进了输入版本，所有尚未保存的草稿须使用新条件重新生成。
        routes = state["routes"]
        if state["result"].missing_fields == ["intent"]:
            routes = RouteDecision.model_validate(services.router(updated)).routes
        return {
            "input": updated,
            "last_reply": reply.model_dump(mode="json"),
            "pending_routes": routes,
            "routes": routes,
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
            output.stage = "reviewed" if outcomes and all(item.ready for item in outcomes) else "draft"
            output.review_status = "passed" if output.stage == "reviewed" else "blocked"
            # 复合请求会同时保存多份草稿：回执只带一个引用时取首个已保存草稿，
            # 其余草稿同样已落库并可经 W10 读取。
            saved = [item.saved for item in outcomes if item.saved is not None]
            if saved:
                output.result_ref = saved[0].result_ref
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
