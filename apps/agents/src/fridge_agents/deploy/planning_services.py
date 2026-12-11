"""③④ 的正式装配：C 的 planning 工作流 + 真实 T01／RAG／Tavily 端口。

与旧的 ④ 临时装配不同，这里不做候选内规划：
`PlanningIntegration` 负责必要条件、检索与工作流调用，候选初审／排序／草稿由
`planning.meal` 与 `planning.meal_extensions` 完成。本模块只提供可信端口与装配：

- `read_context`：T01 授权上下文（MCP 中转 + grant 绑定），语义与
  `factory.make_read_context` 一致；relay 按 grant 改写回执 `context_id` 时归一到本轮请求。
- `search`：A 的 `/v1/recipes/search`，同时把本轮候选留档给独立复核（T04/T05）；
  未配置时返回明确的 `RECIPE_SEARCH_NOT_CONFIGURED`，不伪造检索成功。
- `workflow`：`MealPlanningWorkflow(MealExtensionPlanner(...), web=WebExplorer(...))`；
  Tavily 端口只在 `TAVILY_API_KEY` 存在时启用，生成回执与网页预算写进工具状态目录。
- 模型：`factory._structured_model()`，即 `deploy/model_connections.py` 的服务端模型设置。
"""

import json
import logging
import os
from pathlib import Path

from fridge_bridge.contracts import ErrorBody, digest
from pydantic import SecretStr

from fridge_agents.orchestration.checkpoints import FileCheckpointSaver
from fridge_agents.orchestration.meal import (
    MealInput,
    RecipeSearchData,
    ScopedRead,
)
from fridge_agents.orchestration.transport.adapters import RecipeSearchClient
from fridge_agents.planning.integration import PlanningContext, PlanningIntegration
from fridge_agents.planning.meal_extensions import MealExtensionPlanner, MealPlanningWorkflow
from fridge_agents.planning.web_recipes import WebExplorer, WebLedger, WebPolicy

log = logging.getLogger("fridge_agents.deploy")

# 与既有注入口径一致：专用变量优先，回退 A 的 RAG 配置。
ENV_SEARCH_URL = ("AGENTFRIDGE_RECIPE_SEARCH_URL", "AGENTFRIDGE_RAG_URL")
ENV_SEARCH_TOKEN = ("AGENTFRIDGE_RECIPE_SEARCH_TOKEN", "RAG_API_TOKEN")
ENV_SEARCH_MIN_RELEVANCE = "AGENTFRIDGE_RECIPE_MIN_RELEVANCE"


def _env_text(env, names, *, required=False):
    for name in names:
        value = env.get(name)
        if value is not None and str(value).strip():
            return str(value).strip()
    if required:
        raise RuntimeError("缺少必需环境变量：" + " 或 ".join(names))
    return None


def recipe_searcher(environ=None):
    """A 的菜谱检索客户端；零参调用即按环境变量构造。"""
    env = os.environ if environ is None else environ
    min_relevance = _env_text(env, (ENV_SEARCH_MIN_RELEVANCE,))
    return RecipeSearchClient(
        _env_text(env, ENV_SEARCH_URL, required=True),
        SecretStr(_env_text(env, ENV_SEARCH_TOKEN, required=True)),
        min_relevance=float(min_relevance) if min_relevance is not None else None,
    ).search


class MealWebStore:
    """网页预算与生成回执的持久适配；落在工具状态目录，崩溃后沿原操作恢复。"""

    SUBDIRECTORY = "meal-web"

    def __init__(self, directory):
        self.directory = Path(directory) / self.SUBDIRECTORY

    def _path(self, task_id, context_id):
        return self.directory / f"{digest([task_id, context_id])[:40]}.json"

    def _read(self, path):
        if not path.exists():
            return {}
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            # 账本损坏时不能重新获得预算，直接失败让本轮报错。
            raise ValueError("WEB_LEDGER_INVALID") from exc

    def _write(self, task_id, context_id, **values):
        path = self._path(task_id, context_id)
        record = self._read(path)
        record.update(values)
        record.setdefault("task_id", task_id)
        record.setdefault("context_id", context_id)
        FileCheckpointSaver._write(path, record)

    def load(self, task_id, context_id, input_version):
        """返回本轮可用的 ledger 与生成回执；回执只在同一输入版本复用。"""
        record = self._read(self._path(task_id, context_id))
        ledger = record.get("ledger")
        if ledger is None:
            ledger = WebLedger(task_id=task_id, context_id=context_id).model_dump(
                mode="json"
            )
        generation = record.get("generation") or {}
        receipt = (
            generation.get("receipt")
            if generation.get("input_version") == input_version
            else None
        )
        return ledger, receipt

    def save_ledger(self, ledger):
        ledger = WebLedger.model_validate(ledger)
        self._write(
            ledger.task_id,
            ledger.context_id,
            ledger=ledger.model_dump(mode="json"),
        )

    def save_generation(self, task_id, context_id, input_version, receipt):
        self._write(
            task_id,
            context_id,
            generation={"input_version": input_version, "receipt": receipt},
        )


def make_read_context(settings):
    """③④ 共用的 T01 读取；没配 MCP 时如实返回错误，不伪造上下文。"""
    from fridge_agents.deploy.factory import make_read_context as build_read_context

    if settings.mcp is None:

        def unavailable(value: MealInput) -> ScopedRead:
            return ScopedRead(
                scope=value.scope,
                error=ErrorBody(
                    code="MCP_NOT_CONFIGURED",
                    message="未配置 AGENTFRIDGE_MCP_ENDPOINT，无法读取授权上下文",
                ),
            )

        return unavailable

    read = build_read_context(settings)

    def read_context(value: MealInput) -> ScopedRead:
        result = read(value)
        if result.data is None or result.data.context_id == value.request.context_id:
            return result
        # relay 按 grant 改写 T01 回执的 context_id；本轮真实上下文由运行时持有。
        return PlanningContext(
            scope=result.scope,
            data=result.data.model_copy(
                update={"context_id": value.request.context_id}
            ),
        )

    return read_context


def make_search(evidence: dict):
    """菜谱检索 + 独立复核证据留档；未配置检索时返回明确错误。"""
    try:
        search = recipe_searcher()
    except RuntimeError as exc:
        log.warning(
            "④ 菜谱检索未配置：%s；meal 分支会返回 RECIPE_SEARCH_NOT_CONFIGURED", exc
        )

        def unavailable(value: MealInput, query: str) -> ScopedRead:
            return ScopedRead[RecipeSearchData](
                scope=value.scope,
                error=ErrorBody(
                    code="RECIPE_SEARCH_NOT_CONFIGURED",
                    message="菜谱检索服务未配置（AGENTFRIDGE_RECIPE_SEARCH_URL / RAG_API_TOKEN）",
                ),
            )

        return unavailable

    def recorded(value: MealInput, query: str) -> ScopedRead:
        found = search(value, query)
        if found.data is not None:
            # 复核按同一份候选比对；只保留本轮自己读到的数据。
            evidence[value.request.request_id] = (value, found.data)
        return found

    return recorded


def make_workflow(model, store: MealWebStore):
    from fridge_agents.deploy.tavily_web import TavilyWebClient

    port = TavilyWebClient()
    if port.enabled:
        web = WebExplorer(port, persist=store.save_ledger, policy=WebPolicy())
    else:
        log.warning("未配置 TAVILY_API_KEY：④ 的网页扩展端口保持 disabled")
        web = WebExplorer(None, persist=store.save_ledger, policy=WebPolicy())
    extension = MealExtensionPlanner(model, preparation_port=None)
    return MealPlanningWorkflow(extension, web=web)


def build_main_services(settings, evidence: dict | None = None):
    """主图正式装配：③④ 走 `services.planning`，meal 不再要求 `meal_graph`。"""
    from fridge_agents.deploy.factory import (
        MainServices,
        _proposal_graph,
        _query_handler,
        _read_context_service,
        _split_query,
        _structured_model,
        _supervisor,
    )

    evidence = {} if evidence is None else evidence
    model = _structured_model()
    store = MealWebStore(settings.tool_state_dir)
    planning = PlanningIntegration(
        model,
        make_read_context(settings),
        make_workflow(model, store),
        make_search(evidence),
        web_store=store,
    )
    return MainServices(
        router=_supervisor(settings),
        planning=planning,
        query_handler=_query_handler(settings),
        read_context=_read_context_service(settings),
        proposal_graph=_proposal_graph(settings, evidence),
        split_query=_split_query,
    )


__all__ = [
    "MealWebStore",
    "build_main_services",
    "make_read_context",
    "make_search",
    "make_workflow",
    "recipe_searcher",
]
