"""AgentArts 运行时装配。

入口：`AGENTFRIDGE_RUNTIME_FACTORY=fridge_agents.deploy.factory:build`
（见 orchestration/transport/serve.py）。`build()` 返回 `(AgentRuntime, authorize)`。

未配置的子智能体保持 `CONTRACT_NOT_ENABLED`，不注入假 handler。
③④通过 `AGENTFRIDGE_PLANNING_SERVICES` 显式接入新主图适配；旧④、复核及⑤
仍可分别通过 MEAL_SERVICES / REVIEW_ADAPTER / NIGHT_ADAPTER 按模块:函数接入。
"""

import importlib
import logging
from collections.abc import Callable, Mapping
from pathlib import Path

from pydantic import SecretStr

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
from fridge_agents.orchestration.checkpoints import FileCheckpointSaver
from fridge_agents.orchestration.main import MainServices
from fridge_agents.orchestration.meal import (
    MealInput,
    MealServices,
    ScopedRead,
    build_meal_graph,
)
from fridge_agents.orchestration.runtime import AgentRuntime
from fridge_agents.orchestration.tools import build_orchestration_tools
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
        )
        return executor.read_context(value, refresh=refresh)

    return read_context


def _rag_service(settings: Settings, workspace: Workspace):
    """进程内知识检索（B 的 food RAG）；仅在配置索引文件时启用。"""
    if settings.rag is None or settings.rag.index_path is None:
        return None
    from fridge_agents.analysis.rag.chain import BailianAnswerProvider, FoodRagService
    from fridge_agents.analysis.rag.embeddings import BailianEmbeddings
    from fridge_agents.analysis.rag.retriever import FoodRetriever

    connection = BailianHttpConnection(
        settings.model.base_url, settings.model.api_key, timeout=settings.model.timeout
    )
    embeddings = BailianEmbeddings(connection)
    retriever = FoodRetriever.load(workspace, settings.rag.index_path, embeddings)
    return FoodRagService(retriever, BailianAnswerProvider(connection))


def _nutrition_rag(settings: Settings, catalog):
    """营养候选检索（A 的 RAG API）；需要正式参考目录。"""
    if settings.rag is None:
        return None
    from fridge_agents.analysis.nutrition_rag import NutritionRagClient

    return NutritionRagClient(settings.rag.base_url, settings.rag.api_token, catalog)


def _meal_graph(settings: Settings):
    if settings.meal_services is None:
        return None
    services = instantiate(settings.meal_services)
    if not isinstance(services, MealServices):
        raise SettingsError("AGENTFRIDGE_MEAL_SERVICES 必须返回 MealServices")
    return build_meal_graph(services).compile()


def _review_adapter(settings: Settings):
    if settings.review_adapter is None:
        return None
    reviewer = instantiate(settings.review_adapter)
    if not callable(reviewer):
        raise SettingsError("AGENTFRIDGE_REVIEW_ADAPTER 必须返回可调用对象")
    return reviewer


def _main_services(settings: Settings) -> MainServices:
    if settings.planning_services is None:
        return MainServices(meal_graph=_meal_graph(settings))
    if settings.meal_services is not None:
        raise SettingsError("PLANNING_SERVICES 与旧 MEAL_SERVICES 不能同时配置")
    services = instantiate(settings.planning_services)
    if not isinstance(services, MainServices) or services.planning is None:
        raise SettingsError(
            "AGENTFRIDGE_PLANNING_SERVICES 必须返回含 planning 的 MainServices"
        )
    return services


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


def _identity_factory(settings: Settings):
    if settings.identity_factory is None:
        return None
    factory = instantiate(settings.identity_factory)
    if not callable(factory):
        raise SettingsError("AGENTFRIDGE_IDENTITY_FACTORY 必须返回可调用对象")
    return factory


def build(settings: Settings | None = None) -> tuple[AgentRuntime, Callable]:
    if settings is None:
        raise SettingsError(
            "部署入口尚未验收：须先核实平台身份、TLS 和持久化；当前仅支持离线装配测试"
        )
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

    night_handler, commit_night, reconcile_night, night_compute = _night_adapter(
        settings
    )
    tools = build_orchestration_tools(vision, analysis, night_handler=night_handler)
    runtime = AgentRuntime(
        tools,
        _main_services(settings),
        checkpointer=FileCheckpointSaver(Path(settings.checkpoint_dir)),
        reviewer=_review_adapter(settings),
        commit_night=commit_night,
        reconcile_night=reconcile_night,
        night_compute=night_compute,
    )

    fetcher = MediaFetcher(settings.media)
    authorize = build_authorizer(
        build_registry(settings),
        fetcher,
        settings.identity_field,
        identity_factory=_identity_factory(settings),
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
