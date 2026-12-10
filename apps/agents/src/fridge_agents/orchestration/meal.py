"""④的依赖编排。读取、检索和规划实现由装配端注入。"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Generic, Literal, NotRequired, TypedDict, TypeVar

from fridge_bridge.business import ContextResult, Name
from fridge_bridge.contracts import DTO, ID, ErrorBody
from fridge_bridge.runtime import PlannerRequest
from langgraph.errors import GraphBubbleUp
from langgraph.graph import END, START, StateGraph
from pydantic import Field, JsonValue, model_validator

from fridge_agents.orchestration.tools import PlanningResult

T = TypeVar("T")


class RunScope(DTO):
    household_id: ID
    task_id: ID
    input_version: int = Field(ge=0, strict=True)


class RetrievalPlan(DTO):
    mode: Literal["parallel", "dependent"]
    query: str | None = Field(default=None, min_length=1, max_length=2000)
    missing_fields: list[Name] = Field(default_factory=list)
    question: str | None = None

    @model_validator(mode="after")
    def validate_plan(self):
        if self.missing_fields and not self.question:
            raise ValueError("缺少必要条件时须提供补问")
        if self.mode == "parallel" and not self.missing_fields and not self.query:
            raise ValueError("并行检索须事先具备查询参数")
        return self


class MealInput(DTO):
    request: PlannerRequest
    scope: RunScope
    retrieval: RetrievalPlan
    conditions: dict[str, JsonValue] = Field(default_factory=dict)
    user_turns: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_task(self):
        if self.scope.task_id != self.request.task_id:
            raise ValueError("任务作用域不匹配")
        return self


class RecipeCandidate(DTO):
    recipe_id: str
    recipe: dict[str, JsonValue]
    source: dict[str, JsonValue]
    score: float = Field(ge=-1.00001, le=1.00001)


class RecipeSearchRetrieval(DTO):
    """两阶段检索的自述信息。items 顺序即相关度顺序，不要按 score 重排。"""

    recall_k: int
    recalled: int
    reranked: bool = False
    threshold: float | None = None
    top_score: float | None = None
    rejected: bool = False
    degraded: bool = False


class RecipeSearchData(DTO):
    items: list[RecipeCandidate]
    embedding_model: str
    embedding_profile: str
    retrieval: RecipeSearchRetrieval | None = None


class ScopedRead(DTO, Generic[T]):
    scope: RunScope
    data: T | None = None
    error: ErrorBody | None = None

    @model_validator(mode="after")
    def validate_result(self):
        if (self.data is None) == (self.error is None):
            raise ValueError("读取结果须包含数据或错误")
        return self


class ContextRead(ScopedRead[ContextResult]):
    """具名结果类型保证 checkpoint 可以重新构造模型。"""


class RecipeRead(ScopedRead[RecipeSearchData]):
    pass


@dataclass(frozen=True)
class MealServices:
    read_context: Callable[[MealInput], ScopedRead[ContextResult]]
    search: Callable[[MealInput, str], ScopedRead[RecipeSearchData]]
    build_query: Callable[[MealInput, ContextResult], str]
    meal_handler: Callable[[MealInput, ContextResult, RecipeSearchData], PlanningResult]
    # C 可在此判断哪些上下文缺项需要用户补充，可选历史缺失可继续规划。
    check_requirements: Callable[[MealInput, ContextResult], PlanningResult | None] | None = None
    # 经 MCP 中转读取时，T01 回执的 context_id 由 relay 按 grant 绑定下发，与本轮
    # invocation 不同源；此时不再比对 context_id（家庭、任务、输入版本仍逐项核对）。
    context_from_grant: bool = False


class MealState(TypedDict):
    input: MealInput
    query: NotRequired[str | None]
    context_read: NotRequired[ContextRead | None]
    search_read: NotRequired[RecipeRead | None]
    result: NotRequired[PlanningResult | None]


def _failure(code: str, message: str) -> PlanningResult:
    return PlanningResult(error=ErrorBody(code=code, message=message))


def build_meal_graph(services: MealServices) -> StateGraph[MealState]:
    def prepare(state: MealState):
        value = MealInput.model_validate(state["input"])
        result = None
        if value.retrieval.missing_fields:
            result = PlanningResult(
                reply=value.retrieval.question, missing_fields=value.retrieval.missing_fields
            )
        return {
            "input": value,
            "query": value.retrieval.query,
            "context_read": None,
            "search_read": None,
            "result": result,
        }

    def choose_path(state: MealState):
        if state["result"] is not None:
            return END
        if state["input"].retrieval.mode == "parallel":
            return ["parallel_context", "parallel_search"]
        return "dependent_context"

    def read_context(state: MealState):
        value = state["input"]
        try:
            result = ContextRead.model_validate(services.read_context(value), from_attributes=True)
        except GraphBubbleUp:
            raise
        except Exception:
            result = ContextRead(
                scope=value.scope, error=ErrorBody(code="CONTEXT_READ_FAILED", message="家庭上下文读取失败")
            )
        return {"context_read": result}

    def search(state: MealState):
        value = state["input"]
        try:
            result = RecipeRead.model_validate(services.search(value, state["query"]), from_attributes=True)
        except GraphBubbleUp:
            raise
        except Exception:
            result = RecipeRead(
                scope=value.scope, error=ErrorBody(code="RECIPE_SEARCH_FAILED", message="菜谱检索失败")
            )
        return {"search_read": result}

    def after_context(state: MealState):
        read = state["context_read"]
        if read.error is not None or read.scope != state["input"].scope:
            return "join_reads"
        if not services.context_from_grant and (
            read.data.context_id != state["input"].request.context_id
        ):
            return "join_reads"
        return "check_context_requirements"

    def check_context_requirements(state: MealState):
        try:
            if services.check_requirements is not None:
                required = services.check_requirements(state["input"], state["context_read"].data)
                if required is not None:
                    return {"result": PlanningResult.model_validate(required)}
        except GraphBubbleUp:
            raise
        except Exception:
            return {"result": _failure("CONTEXT_REQUIREMENT_FAILED", "无法核对本轮必要条件")}
        return {}

    def build_query(state: MealState):
        try:
            query = services.build_query(state["input"], state["context_read"].data)
            if not isinstance(query, str) or not query.strip() or len(query) > 2000:
                raise ValueError("查询不合法")
        except GraphBubbleUp:
            raise
        except Exception:
            return {"result": _failure("QUERY_BUILD_FAILED", "无法从本轮上下文构造检索请求")}
        return {"query": query}

    def join_reads(state: MealState):
        value = state["input"]
        context_read, search_read = state["context_read"], state["search_read"]
        for read in (context_read, search_read):
            if read is not None and read.scope != value.scope:
                return {"result": _failure("READ_SCOPE_MISMATCH", "读取结果的家庭、任务或输入版本不匹配")}
            if read is not None and read.error is not None:
                return {"result": PlanningResult(error=read.error)}
        if context_read is None or search_read is None:
            return {"result": _failure("REQUIRED_RESULT_MISSING", "缺少本轮必需的读取结果")}
        if not services.context_from_grant and (
            context_read.data.context_id != value.request.context_id
        ):
            return {"result": _failure("CONTEXT_SCOPE_MISMATCH", "上下文授权引用不匹配")}
        return {}

    def plan(state: MealState):
        value, context, candidates = state["input"], state["context_read"].data, state["search_read"].data
        try:
            if services.check_requirements is not None and value.retrieval.mode == "parallel":
                required = services.check_requirements(value, context)
                if required is not None:
                    return {"result": PlanningResult.model_validate(required)}
            if not candidates.items:
                return {"result": PlanningResult(reply="当前条件下没有匹配菜谱，可补充食材或调整用餐条件。")}
            result = PlanningResult.model_validate(services.meal_handler(value, context, candidates))
            if result.proposal is not None:
                if result.proposal.kind != "meal" or result.proposal.expected_versions != context.versions:
                    raise ValueError("菜谱草稿须绑定本轮上下文版本")
        except GraphBubbleUp:
            raise
        except Exception:
            result = _failure("MEAL_PLANNING_FAILED", "菜谱规划失败或输出校验未通过")
        return {"result": result}

    graph = StateGraph(MealState)
    for name, node in (
        ("prepare", prepare),
        ("parallel_context", read_context),
        ("parallel_search", search),
        ("dependent_context", read_context),
        ("check_context_requirements", check_context_requirements),
        ("build_query", build_query),
        ("dependent_search", search),
        ("join_reads", join_reads),
        ("plan", plan),
    ):
        graph.add_node(name, node)
    graph.add_edge(START, "prepare")
    graph.add_conditional_edges(
        "prepare",
        choose_path,
        {
            "parallel_context": "parallel_context",
            "parallel_search": "parallel_search",
            "dependent_context": "dependent_context",
            END: END,
        },
    )
    graph.add_edge(["parallel_context", "parallel_search"], "join_reads")
    graph.add_conditional_edges(
        "dependent_context",
        after_context,
        {"join_reads": "join_reads", "check_context_requirements": "check_context_requirements"},
    )
    graph.add_conditional_edges(
        "check_context_requirements",
        lambda s: END if s["result"] is not None else "build_query",
        {END: END, "build_query": "build_query"},
    )
    graph.add_conditional_edges(
        "build_query",
        lambda s: END if s["result"] is not None else "dependent_search",
        {END: END, "dependent_search": "dependent_search"},
    )
    graph.add_edge("dependent_search", "join_reads")
    graph.add_conditional_edges(
        "join_reads", lambda s: END if s["result"] is not None else "plan", {END: END, "plan": "plan"}
    )
    graph.add_edge("plan", END)
    return graph
