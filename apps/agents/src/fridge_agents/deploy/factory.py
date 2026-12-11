"""AgentArts 运行时装配。

入口：`AGENTFRIDGE_RUNTIME_FACTORY=fridge_agents.deploy.factory:build`
（见 orchestration/serve.py）。`build()` 返回 `(AgentRuntime, authorize)`。

③④⑤ 已实现，但只有显式打开的开关才会接线，缺配置一律保持现状：

- ③ `AGENTFRIDGE_HEALTH_ENABLED=1` → `health_handler`；否则 `health` 工具仍返回
  `CONTRACT_NOT_ENABLED`。
- 普通查询默认装配 `MainServices.query_handler`（T01 上下文 + DeepSeek 回答），
  `AGENTFRIDGE_QUERY_ENABLED=0` 时保持 None，仍返回固定澄清句。
- ④ `AGENTFRIDGE_MEAL_SERVICES=模块:函数`（例如
  `fridge_agents.orchestration.meal_local:build_meal_services`）→ `MainServices.meal_graph`。
- ⑤ `AGENTFRIDGE_NIGHT_ENABLED=1` → `build_night_handler(证据provider, 模型提取器)`；
  `commit_night`/`reconcile_night` 只在 `AGENTFRIDGE_NIGHT_COMMIT_TARGET` 齐备时装配，
  否则保持 None 并记 WARNING。
- `AGENTFRIDGE_NIGHT_ADAPTER` 是 ⑤ 的旧整体适配器入口，与
  `AGENTFRIDGE_NIGHT_ENABLED` 互斥（Settings 层校验）与 `AGENTFRIDGE_PLANNING_SERVICES`
  一样，只作为兼容开关保留。
"""

import importlib
import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path

from pydantic import SecretStr

from fridge_bridge.business import ContextResult

from fridge_agents.analysis.graph import build_analysis_agent
from fridge_agents.analysis.tools import build_catalog_tools, load_catalog
from fridge_agents.config import Workspace
from fridge_agents.deploy.auth import (
    AuthorizationRegistry,
    StaticAuthorizationRegistry,
    build_authorizer,
    parse_dev_registry,
)
from fridge_agents.deploy.media import MediaFetcher
from fridge_agents.deploy.models import BailianHttpConnection, HttpVisionProvider
from fridge_agents.deploy.settings import Settings, SettingsError
from fridge_agents.errors import AgentFailure
from fridge_agents.orchestration.checkpoints import FileCheckpointSaver
from fridge_agents.orchestration.main import MainInput, MainServices
from fridge_agents.orchestration.meal import (
    MealInput,
    MealServices,
    RetrievalPlan,
    ScopedRead,
    build_meal_graph,
)
from fridge_agents.orchestration.runtime import AgentRuntime
from fridge_agents.orchestration.tools import (
    PlanningHandler,
    PlanningResult,
    build_orchestration_tools,
)
from fridge_agents.orchestration.transport.adapters import (
    StreamableMCPClient,
    ToolExecutor,
)
from fridge_agents.vision.graph import build_vision_agent

log = logging.getLogger("fridge_agents.deploy")


def load_target(target: str) -> object:
    """解析 `模块:函数` 形式的注入表达式。"""
    module, separator, function = target.partition(":")
    if not separator or not module or not function:
        raise SettingsError(f"注入表达式必须是 模块:函数，收到 {target!r}")
    try:
        resolved = getattr(importlib.import_module(module), function)
    except (ImportError, AttributeError) as exc:
        raise SettingsError(f"无法加载注入对象 {target}") from exc
    if not callable(resolved):
        raise SettingsError(f"注入对象 {target} 不可调用")
    return resolved


def instantiate(target: str) -> object:
    """加载并调用注入对象；构造失败统一转成配置错误，便于在启动阶段定位。"""
    factory = load_target(target)
    try:
        return factory()
    except SettingsError:
        raise
    except Exception as exc:
        raise SettingsError(
            f"注入对象 {target} 构造失败：{type(exc).__name__}"
        ) from exc


def build_registry(settings: Settings) -> AuthorizationRegistry:
    if settings.registry_factory:
        registry = instantiate(settings.registry_factory)
        if not hasattr(registry, "lookup"):
            raise SettingsError("授权登记工厂必须返回带 lookup(identity) 的对象")
        return registry
    log.warning(
        "使用 AGENTFRIDGE_DEV_REGISTRY 联调登记表；正式演示前必须换成真实授权登记"
    )
    return StaticAuthorizationRegistry(parse_dev_registry(settings.dev_registry))


def mcp_client(settings: Settings) -> StreamableMCPClient:
    """每轮新建：会话状态属于单次调用，不能跨轮复用。"""
    if settings.mcp is None:
        raise SettingsError("未配置 AGENTFRIDGE_MCP_ENDPOINT，无法发起业务工具调用")
    return StreamableMCPClient(
        settings.mcp.endpoint,
        SecretStr(settings.mcp.token),
        protocol_version=settings.mcp.protocol_version,
        timeout=settings.mcp.timeout,
    )


def make_read_context(
    settings: Settings, *, refresh=False
) -> Callable[[MealInput], ScopedRead]:
    """T01 授权上下文读取；④的 MealServices 可直接注入本函数。"""

    def read_context(value: MealInput) -> ScopedRead:
        executor = ToolExecutor(
            settings.tool_state_dir,
            value.request.request_id,
            value.request.context_id,
            transport=mcp_client(settings),
            request_id_from_grant=True,
        )
        return executor.read_context(value, refresh=refresh)

    return read_context


def _main_context_reader(settings: Settings) -> Callable[[MainInput], ContextResult | None]:
    """③ 用：把主图输入适配成 T01 读取，读到就返回画像快照，失败返回 None。

    主图不直接读 T01（那是装配端的事），但③没有画像快照就只能回 CONTEXT_REQUIRED。
    """
    reader = make_read_context(settings)

    def read(value: MainInput) -> ContextResult | None:
        meal_input = MealInput(
            request=value.request,
            scope=value.scope,
            retrieval=RetrievalPlan(mode="dependent"),
            conditions=value.conditions,
            user_turns=[],
        )
        result = reader(meal_input)
        if result.data is None:
            return None
        # relay 会按 grant 改写 T01 回执里的 context_id；本轮真实 context 由运行时自己持有，
        # 归一后再交给③/查询节点，避免下游把 grant 绑定当成上下文不一致。
        if result.data.context_id != value.request.context_id:
            return result.data.model_copy(update={"context_id": value.request.context_id})
        return result.data

    return read


def _read_context_service(settings: Settings):
    """③ 需要画像快照：没有 MCP 通道时保持 None，主图会按原样返回 CONTEXT_REQUIRED。"""
    if settings.mcp is None:
        return None
    return _main_context_reader(settings)


def _rag_service(settings: Settings, workspace: Workspace):
    """进程内知识检索（B 的 food RAG）；仅在配置索引文件时启用。

    回答模型由 `RAG_ANSWER_PROVIDER` 显式决定（默认 deepseek，可回退 bailian）；
    百炼连接只用于向量化，索引与 `RAG_EMBEDDING_*` 不动。
    """
    if settings.rag is None or settings.rag.index_path is None:
        return None
    from fridge_agents.analysis.rag.chain import FoodRagService, answer_provider
    from fridge_agents.analysis.rag.embeddings import BailianEmbeddings
    from fridge_agents.analysis.rag.retriever import FoodRetriever

    connection = BailianHttpConnection(
        settings.model.base_url, settings.model.api_key, timeout=settings.model.timeout
    )
    embeddings = BailianEmbeddings(connection)
    retriever = FoodRetriever.load(workspace, settings.rag.index_path, embeddings)
    return FoodRagService(retriever, answer_provider(connection=connection))


def _nutrition_rag(settings: Settings, catalog):
    """营养候选检索（A 的 RAG API）；需要正式参考目录。"""
    if settings.rag is None:
        return None
    from fridge_agents.analysis.nutrition_rag import NutritionRagClient

    return NutritionRagClient(
        settings.rag.base_url,
        settings.rag.api_token,
        catalog,
        allow_http=settings.rag_allow_http,
    )


def _meal_graph(settings: Settings, evidence: dict | None = None):
    """④ 饮食建议：`AGENTFRIDGE_MEAL_SERVICES` 指向零参可调用的 MealServices 工厂。

    本地实现即 `fridge_agents.orchestration.meal_local:build_meal_services`。
    传入 `evidence` 时把本轮真实检索结果留档，供独立复核按同一份候选重放证据。
    """
    if settings.meal_services is None:
        return None
    services = instantiate(settings.meal_services)
    if not isinstance(services, MealServices):
        raise SettingsError("AGENTFRIDGE_MEAL_SERVICES 必须返回 MealServices")
    if evidence is not None:
        original = services.search

        def record(value, query):
            found = original(value, query)
            if found.data is not None:
                evidence[value.request.request_id] = (value, found.data)
            return found

        services = replace(services, search=record)
    return build_meal_graph(services).compile()


def _structured_model():
    """结构化输出模型：③ 提取、主管分类与独立语义复核都走同一个严格 JSON 连接。"""
    from fridge_agents.orchestration.health import JsonChatModel, build_chat

    try:
        return JsonChatModel(build_chat(json_mode=True))
    except AgentFailure as exc:
        raise SettingsError(f"结构化模型构造失败：{exc.detail.code}") from exc


def _supervisor(settings: Settings):
    """主管判断：模型分类取代关键词路由，是进入主图的唯一分派点。"""
    from fridge_agents.planning.intent import PlanningIntentRouter

    return PlanningIntentRouter(_structured_model())


_CLAUSE = re.compile(r"[。；;！!？?\n，,]+")
_MEAL_HINTS = (
    "吃什么", "吃啥", "想吃", "菜谱", "做饭", "做一道", "点菜",
    "晚餐", "午餐", "早餐", "晚饭", "午饭", "早饭",
)
_HEALTH_HINTS = (
    "记住", "以后", "长期", "画像", "忌口", "过敏", "不吃", "偏好", "别吃", "不要吃", "不能吃",
)


def _split_query(route: str, text: str) -> str:
    """复合请求按子句分发给 ③/④：路由仍由主管决定，这里只切分原话。"""
    hints = _MEAL_HINTS if route == "meal" else _HEALTH_HINTS
    parts = [part.strip() for part in _CLAUSE.split(text) if part.strip()]
    selected = [part for part in parts if any(hint in part for hint in hints)]
    return "，".join(selected) or text


def _review_context_reader(settings: Settings):
    """复核读 T01：与主图同一条 MCP 通道，失败即拒绝复核。"""
    reader = make_read_context(settings)

    def read(value):
        result = reader(
            MealInput(
                request=value.request,
                scope=value.scope,
                retrieval=RetrievalPlan(mode="dependent"),
                conditions={},
                user_turns=[value.request.query],
            )
        )
        if result.data is None:
            raise ValueError("REVIEW_CONTEXT_UNAVAILABLE")
        # relay 按 grant 改写回执 context_id；本轮真实上下文由运行时持有。
        if result.data.context_id != value.request.context_id:
            return result.data.model_copy(update={"context_id": value.request.context_id})
        return result.data

    return read


def _proposal_graph(settings: Settings, evidence: dict):
    """草稿保存与独立复核：T02 保存 → T04 判定 → T05 复核记录，全部经 MCP。

    只有业务工具 grant 与复核 grant 同时在位才装配；否则 `MainServices.proposal_graph`
    保持 None，草稿不会伪装成已保存。
    """
    missing = [
        name
        for name, value in (
            ("AGENTFRIDGE_MCP_ENDPOINT", settings.mcp),
            ("AGENTFRIDGE_REVIEW_MCP_TOKEN", settings.review_mcp),
        )
        if value is None
    ]
    if missing:
        log.warning(
            "提案保存/独立复核未装配：缺少 %s；降级：proposal_graph=None，"
            "草稿不落库、不做 T04/T05，回执保持 draft/blocked",
            "、".join(missing),
        )
        return None
    from fridge_agents.deploy.proposals import build_proposal_graph, build_review_services
    from fridge_agents.deploy.review_adapter import ProposalReviewer
    from fridge_agents.planning.reviewer import IndependentReviewer

    def meal_evidence(value):
        found = evidence.get(value.request.request_id)
        if found is None:
            raise ValueError("REVIEW_MEAL_EVIDENCE_MISSING")
        return found

    health = IndependentReviewer(
        _structured_model(),
        read_context=_review_context_reader(settings),
    )
    reviewer = ProposalReviewer(
        semantic=_structured_model(),
        read_context=_review_context_reader(settings),
        meal_evidence=meal_evidence,
        health_reviewer=health,
    )
    services = build_review_services(settings, reviewer=reviewer)
    return build_proposal_graph(settings, services)


def _meal_retrieval(settings: Settings):
    """④ 检索依赖判定：开着 ④ 就必须给出判定，否则主图会拒绝编排 meal 路由。

    缺省取 `MealPlanner.retrieval`（依赖式：先取 T01 上下文，再用本轮结果构造
    检索查询），与 `planning/meal.py` 的既定缺省一致，不由模型猜库存。
    """
    if settings.meal_services is None:
        return None
    from fridge_agents.planning.meal import MealPlanner

    return MealPlanner.retrieval


def _health_handler(settings: Settings) -> PlanningHandler | None:
    """③ 家庭健康画像：只有 `AGENTFRIDGE_HEALTH_ENABLED=1` 才装配真实模型处理器。

    未开启时返回 None，`health` 工具继续返回 `CONTRACT_NOT_ENABLED`；
    开启但缺少 `DEEPSEEK_API_KEY` 等配置时在启动阶段失败，不留到首轮空指针。
    """
    if not settings.health_enabled:
        return None
    from fridge_agents.orchestration.health import build_health_handler

    try:
        return build_health_handler()
    except AgentFailure as exc:
        raise SettingsError(f"③健康画像处理器构造失败：{exc.detail.code}") from exc


def _query_handler(settings: Settings) -> Callable[[MainInput], PlanningResult] | None:
    """普通查询：默认装配；显式写 `AGENTFRIDGE_QUERY_ENABLED=0` 时保持 None。

    模型密钥与 MCP 端点都在启动阶段校验，不留到首轮调用。
    """
    if not settings.query_enabled:
        return None
    if settings.mcp is None:
        raise SettingsError("普通查询处理器需要 AGENTFRIDGE_MCP_ENDPOINT（T01 上下文读取）")
    from fridge_agents.deploy.query import build_query_handler
    from fridge_agents.orchestration.health import build_chat

    try:
        return build_query_handler(make_read_context(settings), chat=build_chat())
    except AgentFailure as exc:
        raise SettingsError(f"普通查询处理器构造失败：{exc.detail.code}") from exc



def _main_services(settings: Settings, evidence: dict | None = None) -> MainServices:
    """主图装配：主管判断、③④、查询与提案复核都接同一条真实链路。"""
    evidence = {} if evidence is None else evidence
    if settings.planning_services is not None:
        if settings.meal_services is not None:
            raise SettingsError("PLANNING_SERVICES 与旧 MEAL_SERVICES 不能同时配置")
        services = instantiate(settings.planning_services)
        if not isinstance(services, MainServices) or services.planning is None:
            raise SettingsError(
                "AGENTFRIDGE_PLANNING_SERVICES 必须返回含 planning 的 MainServices"
            )
        return services
    return MainServices(
        router=_supervisor(settings),
        meal_graph=_meal_graph(settings, evidence),
        retrieval=_meal_retrieval(settings),
        query_handler=_query_handler(settings),
        read_context=_read_context_service(settings),
        proposal_graph=_proposal_graph(settings, evidence),
        split_query=_split_query,
    )


def _night_adapter(settings: Settings) -> tuple:
    if settings.night_adapter is None:
        return None, None, None, None
    adapter = instantiate(settings.night_adapter)
    if not isinstance(adapter, Mapping):
        raise SettingsError(
            "AGENTFRIDGE_NIGHT_ADAPTER 必须返回 {handler, commit, reconcile} 映射"
        )
    handler = adapter.get("handler")
    compute = adapter.get("compute")
    if (
        (handler is not None and not callable(handler))
        or (compute is not None and not callable(compute))
        or (handler is None and compute is None)
    ):
        raise SettingsError("AGENTFRIDGE_NIGHT_ADAPTER 须配置 handler 或 compute")
    return handler, adapter.get("commit"), adapter.get("reconcile"), compute


def _night_evidence_provider(settings: Settings):
    """⑤ 证据批读取入口：本地调度按 `模块:函数` 注入，缺省保持 CONTRACT_NOT_ENABLED。

    证据正文来自 A 的本地调度（PostgreSQL 增量 → NightEvidenceBatch），运行时
    不自造证据；未注入时如实拒绝，不把未接入写成已接入。
    """
    if settings.night_evidence_provider is None:

        def not_configured(_request):
            raise AgentFailure(
                "CONTRACT_NOT_ENABLED",
                "夜间证据批适配器尚未接入（AGENTFRIDGE_NIGHT_EVIDENCE_PROVIDER）",
            )

        return not_configured
    # 注入的是零参工厂，返回 `(request) -> NightEvidenceBatch` 的可调用对象；
    # 与 meal_services / night_adapter 的注入口径一致。
    return instantiate(settings.night_evidence_provider)


def _night_model_handler(settings: Settings):
    """⑤ `AGENTFRIDGE_NIGHT_ENABLED=1`：真实模型提取器接到证据批处理器。"""
    from fridge_agents.orchestration import night_model
    from fridge_agents.orchestration.preferences import build_night_handler

    if settings.night_evidence_provider is None:
        log.warning(
            "AGENTFRIDGE_NIGHT_ENABLED=1 但未配置 AGENTFRIDGE_NIGHT_EVIDENCE_PROVIDER："
            "证据批读取仍返回 CONTRACT_NOT_ENABLED"
        )
    try:
        extractor = night_model.build_model_extractor(night_model.build_chat())
    except AgentFailure as exc:
        raise SettingsError(f"⑤夜间偏好模型构造失败：{exc.detail.code}") from exc
    return build_night_handler(_night_evidence_provider(settings), model_extractor=extractor)


def _night_writeback(settings: Settings) -> tuple:
    """⑤ T07 写回：night 与 reviewer 两套 grant 齐备时装配，否则保持 None 并告警。"""
    if not settings.night_enabled:
        return None, None
    missing = [
        name
        for name, value in (
            ("AGENTFRIDGE_NIGHT_MCP_TOKEN", settings.night_mcp),
            ("AGENTFRIDGE_REVIEW_MCP_TOKEN", settings.review_mcp),
        )
        if value is None
    ]
    if missing:
        log.warning(
            "AGENTFRIDGE_NIGHT_ENABLED=1 但夜间写回未装配：缺少 %s；"
            "降级：commit_night/reconcile_night 保持 None（夜间只提取，不写回画像）",
            "、".join(missing),
        )
        return None, None

    from fridge_agents.deploy.night_commit import build_night_commit

    try:
        commit, reconcile = build_night_commit(
            settings,
            _night_evidence_provider(settings),
            _structured_model(),
        )
    except AgentFailure as exc:
        raise SettingsError(f"⑤夜间写回构造失败：{exc.detail.code}") from exc
    return commit, reconcile


def _night_wiring(settings: Settings) -> tuple:
    """⑤ 的统一装配：旧整体适配器优先，其次才是显式开关（两者互斥）。"""
    handler, commit, reconcile, compute = _night_adapter(settings)
    if handler is not None or compute is not None:
        return handler, commit, reconcile, compute
    if not settings.night_enabled:
        return None, None, None, None
    commit, reconcile = _night_writeback(settings)
    return _night_model_handler(settings), commit, reconcile, None


def _night_dry_run_commit(request, inference):
    """dry-run：把已提取的推测条数回执出去，不调用 T07。"""
    from fridge_bridge.runtime import RuntimeResponse

    items = getattr(inference, "suggestions", None) or []
    return RuntimeResponse(
        request_id=request.request_id,
        task_id=request.task_id,
        invocation_id=request.invocation_id,
        state="succeeded",
        reply=f"已提取 {len(items)} 条偏好推测（dry-run：未写回画像）",
        result_ref=None,
        review_status="not_required",
        missing_fields=[],
        error=None,
    )


def _identity_factory(settings: Settings):
    if settings.identity_factory is None:
        return None
    factory = instantiate(settings.identity_factory)
    if not callable(factory):
        raise SettingsError("AGENTFRIDGE_IDENTITY_FACTORY 必须返回可调用对象")
    return factory


def build(settings: Settings | None = None) -> tuple[AgentRuntime, Callable]:
    settings = settings or Settings.from_env()
    workspace = Workspace(settings.workspace)
    # 必须在导入 LangChain / Pillow 之后、首次使用之前调用，缓存才会落在工作区。
    workspace.configure_process()

    catalog = load_catalog(workspace, settings.catalog)
    vision = build_vision_agent(
        HttpVisionProvider(
            settings.model.base_url,
            settings.model.api_key,
            model=settings.model.vision_model,
            timeout=settings.model.timeout,
        ),
        workspace,
    )
    analysis = build_analysis_agent(
        build_catalog_tools(catalog),
        _rag_service(settings, workspace),
        nutrition_rag=_nutrition_rag(settings, catalog),
    )

    night_handler, commit_night, reconcile_night, night_compute = _night_wiring(settings)
    if settings.night_commit_dryrun and commit_night is None:
        # T07 提案绑定未就绪时只回执提取结果，绝不伪造写回成功。
        commit_night = _night_dry_run_commit
    tools = build_orchestration_tools(
        vision,
        analysis,
        health_handler=_health_handler(settings),
        night_handler=night_handler,
        # 走 MCP 中转时 T01 的 context_id 由 grant 绑定，不做等值比对。
        context_from_grant=settings.mcp is not None,
    )
    # 本轮真实检索证据：规划时留档，独立复核按同一份候选比对。
    evidence: dict = {}
    runtime = AgentRuntime(
        tools,
        _main_services(settings, evidence),
        checkpointer=FileCheckpointSaver(Path(settings.checkpoint_dir)),
        commit_night=commit_night,
        reconcile_night=reconcile_night,
        night_compute=night_compute,
    )

    fetcher = MediaFetcher(settings.media)
    grants = None
    if settings.media_grant_url is not None:
        # 逐事件媒体授权由后端签发；未配置时只认静态登记表里的 media。
        from fridge_agents.deploy.media_grants import BackendMediaGrants

        grants = BackendMediaGrants(settings.media_grant_url, settings.media_service_token)
    authorize = build_authorizer(
        build_registry(settings),
        fetcher,
        settings.identity_field,
        identity_factory=_identity_factory(settings),
        default_identity=settings.default_identity,
        grants=grants,
    )
    log.info(
        "AgentArts 运行时已装配：workspace=%s model=%s enabled=%s 工具=%s",
        workspace.root,
        settings.model.vision_model,
        sorted(tools.enabled),
        settings.entry_flags,
    )
    return runtime, authorize



def build_configured():
    """Opt-in runtime entry point for infrastructure with trusted platform identity."""
    settings = Settings.from_env()
    if settings.registry_factory is None or settings.identity_factory is None:
        raise SettingsError("共享环境必须配置平台身份提取及真实授权登记")
    return build(settings)
