"""将子智能体实现绑定到五个内部 LangChain Tool。"""

from collections.abc import Callable
from dataclasses import dataclass

from fridge_bridge.business import ContextResult, InferencePayload, Name, ProposalCreate, Text
from fridge_bridge.contracts import DTO, ErrorBody
from fridge_bridge.runtime import NightRequest, PlannerRequest
from fridge_bridge.vision import validate_observation
from langchain.tools import tool
from langchain_core.runnables import Runnable
from langchain_core.tools import BaseTool
from pydantic import Field, model_validator

from fridge_agents.analysis.schemas import AnalysisInput, AnalysisResult
from fridge_agents.vision.schemas import VisionInput, VisionResult


class PlanningResult(DTO):
    """③④的图内结果。草稿交给后续校验、复核和保存节点。"""

    reply: Text | None = None
    missing_fields: list[Name] = Field(default_factory=list, max_length=30)
    proposal: ProposalCreate | None = None
    error: ErrorBody | None = None

    @model_validator(mode="after")
    def validate_outcome(self):
        if self.error is not None:
            if self.reply is not None or self.proposal is not None or self.missing_fields:
                raise ValueError("失败结果不能携带回复、草稿或补问")
        elif self.reply is None and self.proposal is None:
            raise ValueError("规划结果必须包含回复或草稿")
        if self.missing_fields and (self.reply is None or self.proposal is not None):
            raise ValueError("补问必须包含问题，草稿须等必要信息齐备后生成")
        return self


class NightResult(DTO):
    """⑤的提取结果，默认值表示已处理证据并判定无变更。"""

    inference: InferencePayload | None = None
    error: ErrorBody | None = None

    @model_validator(mode="after")
    def validate_outcome(self):
        if self.inference is not None and (self.error is not None or not self.inference.inferred_updates):
            raise ValueError("偏好推测必须包含有效更新且无错误，无更新时返回空结果")
        return self


PlanningHandler = Callable[[PlannerRequest, ContextResult | None], PlanningResult]
NightHandler = Callable[[NightRequest], NightResult]


@dataclass(frozen=True)
class OrchestrationTools:
    recognize: BaseTool
    analyze: BaseTool
    health: BaseTool
    meal: BaseTool
    night: BaseTool
    enabled: frozenset[str] = frozenset({"recognize", "analyze"})


def _not_enabled(capability: str) -> ErrorBody:
    return ErrorBody(code="CONTRACT_NOT_ENABLED", message=f"{capability}暂未接入")


def _plan(
    request: PlannerRequest,
    context: ContextResult | None,
    handler: PlanningHandler | None,
    *,
    kind: str,
    capability: str,
    strict_context: bool = True,
) -> PlanningResult:
    # 经 MCP 中转读取时，T01 回执的 context_id 由 relay 按 grant 下发，与本轮 invocation
    # 不同源；此时不比对该字段（家庭与任务仍由上游授权校验）。
    if strict_context and context is not None and context.context_id != request.context_id:
        raise ValueError("授权上下文与规划请求不匹配")
    if handler is None:
        return PlanningResult(error=_not_enabled(capability))
    result = PlanningResult.model_validate(handler(request, context))
    if result.proposal is not None and result.proposal.kind != kind:
        raise ValueError("草稿类型与规划节点不匹配")
    return result


def build_orchestration_tools(
    vision_agent: Runnable,
    analysis_agent: Runnable,
    *,
    health_handler: PlanningHandler | None = None,
    meal_handler: PlanningHandler | None = None,
    night_handler: NightHandler | None = None,
    context_from_grant: bool = False,
) -> OrchestrationTools:
    """复用 B 的已编译子图，③④⑤通过关键字参数接入处理函数。"""

    @tool
    def recognize(request: VisionInput) -> VisionResult:
        """识别设备事件的单张物体图，关联原事件与帧。"""
        result = VisionResult.model_validate(vision_agent.invoke({"input": request})["result"])
        if result.response is not None:
            validate_observation(request.request, result.response)
        return result

    @tool
    def analyze(request: AnalysisInput) -> AnalysisResult:
        """使用已确认的食品和条件分析营养与保存信息。"""
        return AnalysisResult.model_validate(analysis_agent.invoke({"input": request})["result"])

    @tool
    def health(request: PlannerRequest, context: ContextResult | None = None) -> PlanningResult:
        """使用授权画像和用户原话准备画像草稿或补问。"""
        return _plan(
            request,
            context,
            health_handler,
            kind="health",
            capability="健康画像",
            strict_context=not context_from_grant,
        )

    @tool
    def meal(request: PlannerRequest, context: ContextResult | None = None) -> PlanningResult:
        """处理用餐请求并生成菜谱草稿、补问或说明。"""
        return _plan(
            request,
            context,
            meal_handler,
            kind="meal",
            capability="饮食建议",
            strict_context=not context_from_grant,
        )

    @tool
    def night(request: NightRequest) -> NightResult:
        """从授权批次的证据中提取偏好推测。"""
        if night_handler is None:
            return NightResult(error=_not_enabled("夜间偏好学习"))
        result = NightResult.model_validate(night_handler(request))
        if result.inference is not None and set(result.inference.evidence_ids) - set(request.evidence_refs):
            raise ValueError("偏好推测包含当前批次之外的证据")
        return result

    enabled = {"recognize", "analyze"}
    for name, handler in (("health", health_handler), ("meal", meal_handler), ("night", night_handler)):
        if handler is not None:
            enabled.add(name)
    return OrchestrationTools(recognize, analyze, health, meal, night, frozenset(enabled))
