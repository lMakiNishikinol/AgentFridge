"""单图结果的调用层分流及已确认食品的逐项分析输入。"""

from hashlib import sha256
import json
from typing import Annotated, Literal

from fridge_bridge.vision import VisionRequest, validate_observation
from pydantic import Field, StringConstraints

from fridge_agents.analysis.schemas import AnalysisInput
from fridge_agents.vision.schemas import StrictModel, VisionResult


class ObservationBinding(StrictModel):
    event_id: Annotated[str, StringConstraints(min_length=1)]
    observed_event_version: int = Field(ge=0, strict=True)
    inference_run_id: Annotated[str, StringConstraints(min_length=1)]
    observation_ref: Annotated[str, StringConstraints(min_length=1)]
    observation_version: int = Field(ge=0, strict=True)
    observation_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class TrustedDecision(StrictModel):
    """仅接收调用层已经鉴权并核验当前版本的结论。"""

    binding: ObservationBinding
    kind: Literal["non_food", "confirmed_food_list"]
    food_indices: tuple[Annotated[int, Field(ge=0, strict=True)], ...] = ()


def observation_sha256(result: VisionResult) -> str:
    """对①结果的规范 JSON 计算摘要，独立于模型原始响应摘要。"""
    payload = json.dumps(result.model_dump(mode="json"), sort_keys=True, separators=(",", ":"),
                         ensure_ascii=False, allow_nan=False)
    return sha256(payload.encode("utf-8")).hexdigest()


def prepare_analysis_handoff(
    request: VisionRequest,
    result: VisionResult,
    *,
    binding: ObservationBinding | None = None,
    decision: TrustedDecision | None = None,
) -> tuple[str, tuple[AnalysisInput, ...]]:
    """使用原请求及固定观察生成逐项输入，无需重新读取图片。"""
    result = VisionResult.model_validate(result.model_dump())
    if result.error is not None:
        return "failed", ()
    observation = validate_observation(request, result.response)
    if decision is not None:
        decision = TrustedDecision.model_validate(decision.model_dump())
        if (binding is None or decision.binding != binding
                or (binding.event_id, binding.observed_event_version, binding.inference_run_id,
                    binding.observation_sha256) != (
                    observation.event_id, observation.observed_event_version, observation.inference_run_id,
                    observation_sha256(result))):
            raise ValueError("确认与当前固定观察绑定不一致")
        if decision.kind == "non_food":
            if observation.items or decision.food_indices:
                raise ValueError("非食品结论与观察冲突")
            return "explicit_non_food", ()

    items = observation.items
    if decision is not None:
        indices = decision.food_indices
        if len(items) < 2 or sorted(indices) != list(range(len(items))):
            raise ValueError("清单确认必须覆盖本次全部食品，且下标唯一")
    if not items:
        return ("non_food_candidate" if result.non_food_evidence else "insufficient_evidence"), ()
    if len(items) > 1 and decision is None:
        return "waiting_food_list_confirmation", ()
    if any(item.name is None or "leftover_confirmation" in item.information_gaps
           or "leftover_confirmation_scope" in item.information_gaps
           or "item_separation" in item.information_gaps for item in items):
        return "uncertain", ()
    request_id = request.request_id
    return "ready", tuple(
        AnalysisInput(request_id=request_id if len(items) == 1 else f"{request_id}-food-{index}",
                      food_name=item.name, confirmed_leftover=item.category == "leftover")
        for index, item in enumerate(items)
    )
