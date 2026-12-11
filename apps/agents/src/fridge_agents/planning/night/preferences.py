"""⑤ 夜间偏好聚合与处理函数（功能模块归位，旧导入路径保留兼容）。

已完成：纯聚合打分、handler、零参装配、带原文核验的结构化模型适配。
未完成：PG 增量读取、证据批构造适配器、T07 写回、真实模型在线验证、
本地调度触发、跨批墓碑、成熟度契约字段。

批次窗口口径（**待 A 确认**）：提案采用 7 天滚动窗口，
``window_start``／``window_end`` 由 A 的调度提供。``effective_days`` 固定表示
窗口内强证据覆盖的家庭自然日数。理由是需求原文要求“七天按家庭有有效行为记录的
自然日计算，不足七天时大幅降低影响”；若批次采用增量口径，每晚
``effective_days`` 约为 1、成熟度恒为 0.20，历史总结将永远降权，与需求冲突。
"""

import importlib
import os
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from itertools import islice
from typing import Literal

from fridge_bridge.business import InferencePayload, Text, Version
from fridge_bridge.contracts import DTO, ID, ErrorBody
from fridge_bridge.runtime import NightRequest
from pydantic import AwareDatetime, ConfigDict, Field, ValidationError, model_validator

from fridge_agents.errors import AgentFailure
from fridge_agents.orchestration.tools import NightHandler, NightResult

PreferenceKey = Literal["food_preference", "meal_time", "cooking_preference"]
EvidenceKind = Literal[
    "recipe_accepted",
    "recipe_prepared",
    "recipe_eaten",
    "evaluation",
]


class NightDTO(DTO):
    model_config = ConfigDict(revalidate_instances="always")


class PreferenceSignal(NightDTO):
    """一条结构化偏好候选；oppose 表示该证据反对同一候选值。"""

    key: PreferenceKey
    value: Text
    stance: Literal["support", "oppose"] = "support"


class NightEvidence(NightDTO):
    """可信适配层提供的单条授权证据正文。"""

    evidence_id: ID
    kind: EvidenceKind
    occurred_at: AwareDatetime
    version: Version
    state: Literal["active", "corrected", "withdrawn", "deleted"] = "active"
    valid: bool = True
    structured_preferences: list[PreferenceSignal] = Field(
        default_factory=list, max_length=30
    )
    feedback_text: Text | None = None


class InvalidatedPreference(NightDTO):
    """由③或业务层给出的失效推测墓碑，后续批次不得自动复活。"""

    inference_id: ID
    key: PreferenceKey
    value: Text
    state: Literal["corrected", "withdrawn"]


class NightEvidenceBatch(NightDTO):
    """与 NightRequest 绑定的本地证据正文，不属于公共传输 DTO。"""

    batch_id: ID
    context_id: ID
    expected_profile_version: Version
    window_start: AwareDatetime
    window_end: AwareDatetime
    evidence: list[NightEvidence] = Field(min_length=1, max_length=100)
    invalidated_preferences: list[InvalidatedPreference] = Field(
        default_factory=list, max_length=100
    )

    @model_validator(mode="after")
    def validate_batch_window(self):
        if self.window_start >= self.window_end:
            raise ValueError("批次窗口起始时间必须早于结束时间")
        if self.window_end - self.window_start > timedelta(days=31):
            raise ValueError("批次窗口跨度不得超过 31 天")
        if any(
            item.occurred_at < self.window_start or item.occurred_at > self.window_end
            for item in self.evidence
        ):
            raise ValueError("证据发生时间必须落在批次窗口内")
        ids = [item.evidence_id for item in self.evidence]
        if len(ids) != len(set(ids)):
            raise ValueError("夜间证据引用必须唯一")
        return self


class TextEvidence(NightDTO):
    """可交给可选模型的最小自由文本视图。"""

    evidence_id: ID
    kind: EvidenceKind
    occurred_at: AwareDatetime
    text: Text


class ExtractedPreference(PreferenceSignal):
    """模型提取结果必须逐条回指本批自由文本证据。"""

    evidence_id: ID


class ScoredPreference(NightDTO):
    key: PreferenceKey
    value: Text
    support_evidence_ids: list[ID] = Field(min_length=1, max_length=30)
    oppose_evidence_ids: list[ID] = Field(max_length=30)
    score: Decimal = Field(ge=0)
    consistency: Decimal = Field(ge=0, le=1)
    support_count: int = Field(ge=0)
    oppose_count: int = Field(ge=0)


class PreferenceAggregation(NightDTO):
    effective_days: int = Field(ge=0)
    strong_evidence_count: int = Field(ge=0)
    weak_evidence_count: int = Field(ge=0)
    maturity_factor: Decimal = Field(ge=0, le=1)
    candidates: list[ScoredPreference] = Field(max_length=100)


@dataclass(frozen=True)
class PreferenceConfig:
    """⑤的集中可调参数；家庭自然日仅按配置的固定 UTC 偏移计算。

    固定偏移不依赖 Windows 或运行镜像中的可选时区数据库；项目当前只需要
    家庭业务日边界，不在本配置内处理夏令时规则。
    """

    timezone_offset_minutes: int = 480
    mature_effective_days: int = 7
    minimum_support_count: int = 2
    immature_weight: Decimal = Decimal("0.20")
    accepted_weight: Decimal = Decimal("0.25")
    prepared_weight: Decimal = Decimal("1.00")
    eaten_weight: Decimal = Decimal("1.25")
    evaluation_weight: Decimal = Decimal("1.50")
    minimum_score: Decimal = Decimal("1.00")
    minimum_consistency: Decimal = Decimal("0.67")

    def __post_init__(self):
        decimal_fields = (
            "immature_weight",
            "accepted_weight",
            "prepared_weight",
            "eaten_weight",
            "evaluation_weight",
            "minimum_score",
            "minimum_consistency",
        )
        try:
            for name in decimal_fields:
                value = Decimal(str(getattr(self, name)))
                if not value.is_finite():
                    raise ValueError("偏好配置数字必须有限")
                object.__setattr__(self, name, value)
        except (InvalidOperation, ValueError) as exc:
            raise ValueError("偏好配置数字无效") from exc
        if (
            isinstance(self.timezone_offset_minutes, bool)
            or not isinstance(self.timezone_offset_minutes, int)
            or not -1439 <= self.timezone_offset_minutes <= 1439
        ):
            raise ValueError("偏好配置的家庭固定偏移无效")
        if (
            isinstance(self.mature_effective_days, bool)
            or not isinstance(self.mature_effective_days, int)
            or self.mature_effective_days < 1
        ):
            raise ValueError("成熟度有效日阈值必须为正整数")
        if (
            isinstance(self.minimum_support_count, bool)
            or not isinstance(self.minimum_support_count, int)
            or self.minimum_support_count < 1
        ):
            raise ValueError("候选支持证据条数下限必须为正整数")
        if not Decimal(0) <= self.immature_weight <= Decimal(1):
            raise ValueError("未成熟权重必须位于 0 到 1")
        weights = (
            self.accepted_weight,
            self.prepared_weight,
            self.eaten_weight,
            self.evaluation_weight,
            self.minimum_score,
        )
        if any(weight < 0 for weight in weights):
            raise ValueError("证据权重和最低分不能为负数")
        if not Decimal(0) <= self.minimum_consistency <= Decimal(1):
            raise ValueError("一致性阈值必须位于 0 到 1")

    def evidence_weight(self, kind: EvidenceKind) -> Decimal:
        return {
            "recipe_accepted": self.accepted_weight,
            "recipe_prepared": self.prepared_weight,
            "recipe_eaten": self.eaten_weight,
            "evaluation": self.evaluation_weight,
        }[kind]


DEFAULT_PREFERENCE_CONFIG = PreferenceConfig()
EvidenceProvider = Callable[[NightRequest], NightEvidenceBatch]
ModelExtractor = Callable[[tuple[TextEvidence, ...]], Iterable[ExtractedPreference]]


def _normalized_value(value: str) -> str:
    return " ".join(value.split()).casefold()


def _active_evidence(evidence: NightEvidence) -> bool:
    return evidence.state == "active" and evidence.valid


def _aggregate_preferences(
    batch: NightEvidenceBatch,
    *,
    config: PreferenceConfig = DEFAULT_PREFERENCE_CONFIG,
    model_preferences: Iterable[ExtractedPreference] = (),
) -> PreferenceAggregation:
    """按自然日、证据强弱和一致性确定性聚合偏好候选。"""

    # 固定偏移真实参与跨日换算，且避免 Windows / 运行镜像依赖可选 tzdata。
    household_timezone = timezone(timedelta(minutes=config.timezone_offset_minutes))
    active = [item for item in batch.evidence if _active_evidence(item)]
    strong = [item for item in active if item.kind != "recipe_accepted"]
    effective_days = len(
        {item.occurred_at.astimezone(household_timezone).date() for item in strong}
    )
    maturity = (
        Decimal(1)
        if effective_days >= config.mature_effective_days
        else config.immature_weight
    )
    evidence_order = {
        item.evidence_id: index for index, item in enumerate(batch.evidence)
    }
    active_by_id = {item.evidence_id: item for item in active}

    # 同一条证据对同一候选只计一次，避免重复字段或模型重复输出放大权重。
    stances: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    display_values: dict[tuple[str, str], str] = {}
    for item in active:
        for signal in item.structured_preferences:
            normalized = _normalized_value(signal.value)
            candidate = (signal.key, normalized)
            display_values.setdefault(candidate, signal.value)
            stances[(item.evidence_id, *candidate)].add(signal.stance)
    grounded = 0
    for extracted in model_preferences:
        item = active_by_id.get(extracted.evidence_id)
        if (
            item is None
            or item.feedback_text is None
            or extracted.value not in item.feedback_text
        ):
            # 单条无依据的模型引用直接丢弃；整批都没有依据才判模型失败。
            continue
        grounded += 1
        normalized = _normalized_value(extracted.value)
        candidate = (extracted.key, normalized)
        display_values.setdefault(candidate, extracted.value)
        stances[(extracted.evidence_id, *candidate)].add(extracted.stance)
    if model_preferences and not grounded:
        raise AgentFailure(
            "NIGHT_MODEL_EVIDENCE_INVALID", "模型结果引用了无效或无文本的证据"
        )

    invalidated = {
        (item.key, _normalized_value(item.value))
        for item in batch.invalidated_preferences
    }
    grouped: dict[tuple[str, str], dict[str, object]] = defaultdict(
        lambda: {
            "support": Decimal(0),
            "oppose": Decimal(0),
            "support_evidence_ids": set(),
            "oppose_evidence_ids": set(),
        }
    )
    for (evidence_id, key, normalized), directions in stances.items():
        item = active_by_id[evidence_id]
        weight = config.evidence_weight(item.kind)
        target = grouped[(key, normalized)]
        for direction in directions:
            target[direction] += weight
            target[f"{direction}_evidence_ids"].add(evidence_id)

    candidates = []
    for identity, values in grouped.items():
        if identity in invalidated:
            continue
        support = values["support"]
        oppose = values["oppose"]
        support_ids = values["support_evidence_ids"]
        oppose_ids = values["oppose_evidence_ids"]
        # 弱接受记录不能仅凭数量生成推测；强证据必须支持当前候选。
        if not any(active_by_id[eid].kind != "recipe_accepted" for eid in support_ids):
            continue
        total = support + oppose
        if (
            total == 0
            or support <= oppose
            or len(support_ids) < config.minimum_support_count
        ):
            continue
        consistency = support / total
        score = support * consistency * maturity
        if consistency < config.minimum_consistency or score < config.minimum_score:
            continue
        candidates.append(
            ScoredPreference(
                key=identity[0],
                value=display_values[identity],
                support_evidence_ids=sorted(
                    support_ids, key=evidence_order.__getitem__
                )[:30],
                oppose_evidence_ids=sorted(oppose_ids, key=evidence_order.__getitem__)[
                    :30
                ],
                score=score,
                consistency=consistency,
                support_count=len(support_ids),
                oppose_count=len(oppose_ids),
            )
        )
    candidates.sort(key=lambda item: (item.key, _normalized_value(item.value)))
    return PreferenceAggregation(
        effective_days=effective_days,
        strong_evidence_count=len(strong),
        weak_evidence_count=len(active) - len(strong),
        maturity_factor=maturity,
        candidates=candidates,
    )


def aggregate_preferences(
    batch: NightEvidenceBatch,
    *,
    config: PreferenceConfig = DEFAULT_PREFERENCE_CONFIG,
    model_preferences: Iterable[ExtractedPreference] = (),
) -> PreferenceAggregation:
    """聚合偏好；数字配置或算术异常统一转成可识别失败。"""

    try:
        batch = NightEvidenceBatch.model_validate(batch)
        model_preferences = tuple(islice(model_preferences, 3001))
        if len(model_preferences) > 3000:
            raise AgentFailure("NIGHT_MODEL_OUTPUT_INVALID", "模型条目超过聚合上限")
        model_preferences = tuple(
            ExtractedPreference.model_validate(item) for item in model_preferences
        )
        return _aggregate_preferences(
            batch, config=config, model_preferences=model_preferences
        )
    except AgentFailure:
        raise
    except (ArithmeticError, TypeError, ValueError) as exc:
        raise AgentFailure("NIGHT_CONFIG_INVALID", "夜间偏好聚合配置无效") from exc


def _validate_batch(request: NightRequest, batch: NightEvidenceBatch) -> None:
    if (
        len(request.evidence_refs) != len(set(request.evidence_refs))
        or batch.batch_id != request.batch_id
        or batch.context_id != request.context_id
        or batch.expected_profile_version != request.expected_profile_version
        or {item.evidence_id for item in batch.evidence} != set(request.evidence_refs)
    ):
        raise AgentFailure(
            "NIGHT_EVIDENCE_SCOPE_MISMATCH", "夜间证据正文与授权批次不匹配"
        )


def build_night_handler(
    evidence_provider: EvidenceProvider,
    *,
    config: PreferenceConfig = DEFAULT_PREFERENCE_CONFIG,
    model_extractor: ModelExtractor | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> NightHandler:
    """装配 tools.py 所需 handler；证据读取和模型调用均由外部显式注入。"""

    def handler(request: NightRequest) -> NightResult:
        try:
            request = NightRequest.model_validate(request)

            def assert_live():
                if clock() >= request.execution_not_after:
                    raise AgentFailure("EXECUTION_EXPIRED", "夜间提取请求已过执行期限")

            assert_live()
            try:
                provided = evidence_provider(request)
            except AgentFailure:
                raise
            except Exception as exc:
                raise AgentFailure(
                    "NIGHT_EVIDENCE_PROVIDER_FAILED", "夜间证据读取失败"
                ) from exc
            try:
                batch = NightEvidenceBatch.model_validate(provided)
            except (TypeError, ValueError, ValidationError) as exc:
                raise AgentFailure(
                    "NIGHT_EVIDENCE_INVALID", "夜间证据正文校验失败"
                ) from exc
            _validate_batch(request, batch)
            if any(item.occurred_at > clock() for item in batch.evidence):
                raise AgentFailure("NIGHT_EVIDENCE_FUTURE", "夜间证据不能来自未来")
            assert_live()

            extracted: tuple[ExtractedPreference, ...] = ()
            discarded_model_references = 0
            if model_extractor is not None:
                texts = tuple(
                    TextEvidence(
                        evidence_id=item.evidence_id,
                        kind=item.kind,
                        occurred_at=item.occurred_at,
                        text=item.feedback_text,
                    )
                    for item in batch.evidence
                    if _active_evidence(item) and item.feedback_text is not None
                )
                if texts:
                    try:
                        # 兼容流式适配器，但不无限消费错误模型输出。
                        raw_preferences = tuple(islice(model_extractor(texts), 3001))
                        if len(raw_preferences) > 3000:
                            raise ValueError("模型偏好条目超过批次上限")
                        validated = tuple(
                            ExtractedPreference.model_validate(item)
                            for item in raw_preferences
                        )
                    except AgentFailure:
                        raise
                    except (TypeError, ValueError, ValidationError) as exc:
                        raise AgentFailure(
                            "NIGHT_MODEL_OUTPUT_INVALID", "偏好模型输出校验失败"
                        ) from exc
                    except Exception as exc:
                        raise AgentFailure(
                            "NIGHT_MODEL_PROVIDER_FAILED", "偏好模型提取失败"
                        ) from exc
                    allowed_ids = {item.evidence_id for item in texts}
                    discarded_model_references = sum(
                        item.evidence_id not in allowed_ids for item in validated
                    )
                    if validated and discarded_model_references * 2 > len(validated):
                        raise AgentFailure(
                            "NIGHT_MODEL_EVIDENCE_INVALID",
                            "偏好模型多数结果引用了当前文本证据之外的标识",
                        )
                    extracted = tuple(
                        item for item in validated if item.evidence_id in allowed_ids
                    )

            aggregation = aggregate_preferences(
                batch, config=config, model_preferences=extracted
            )
            assert_live()
            if not aggregation.candidates:
                return NightResult()
            evidence_ids = [
                evidence_id
                for evidence_id in request.evidence_refs
                if any(
                    evidence_id in item.support_evidence_ids
                    for item in aggregation.candidates
                )
            ]
            oppose_count = sum(item.oppose_count for item in aggregation.candidates)
            maturity = (
                "成熟" if aggregation.maturity_factor == Decimal(1) else "未成熟降权"
            )
            discarded = (
                f"，模型越界引用已丢弃{discarded_model_references}条"
                if discarded_model_references
                else ""
            )
            inference = InferencePayload(
                summary=(
                    f"有效记录日{aggregation.effective_days}天，"
                    f"强证据{aggregation.strong_evidence_count}条，"
                    f"弱证据{aggregation.weak_evidence_count}条，"
                    f"候选反对证据{oppose_count}条{discarded}，"
                    f"历史总结{maturity}；形成{len(aggregation.candidates)}项待确认偏好推测。"
                ),
                evidence_ids=evidence_ids,
                inferred_updates=[
                    {
                        "key": item.key,
                        "value": item.value,
                        "evidence_ids": item.support_evidence_ids,
                    }
                    for item in aggregation.candidates
                ],
            )
            return NightResult(inference=inference)
        except AgentFailure as exc:
            return NightResult(
                error=ErrorBody(
                    code=exc.detail.code,
                    message=exc.detail.message,
                )
            )
        except Exception:  # noqa: BLE001 - handler 边界不向调度器泄漏单批异常
            return NightResult(
                error=ErrorBody(
                    code="NIGHT_AGGREGATION_FAILED",
                    message="夜间偏好聚合失败",
                )
            )

    return handler


def night_adapter() -> dict[str, object | None]:
    """AgentArts 零参装配入口；T07 仍由 A 的适配器替换。"""

    def evidence_not_configured(_: NightRequest) -> NightEvidenceBatch:
        raise AgentFailure("CONTRACT_NOT_ENABLED", "夜间证据批构造适配器暂未接入")

    evidence_provider: EvidenceProvider = evidence_not_configured
    provider_path = os.environ.get("AGENTFRIDGE_NIGHT_EVIDENCE_PROVIDER")
    if provider_path:
        try:
            module_name, separator, function_name = provider_path.partition(":")
            if (
                separator != ":"
                or not module_name
                or not function_name
                or ":" in function_name
            ):
                raise ValueError("夜间证据 provider 必须使用 模块:函数 格式")
            loaded = getattr(importlib.import_module(module_name), function_name)
            if not callable(loaded):
                raise TypeError("夜间证据 provider 不可调用")
            evidence_provider = loaded
        except Exception as exc:
            raise AgentFailure(
                "NIGHT_PROVIDER_CONFIG_INVALID",
                "夜间证据 provider 配置无效",
            ) from exc

    model_extractor = None
    model_factory_path = os.environ.get("AGENTFRIDGE_NIGHT_MODEL_FACTORY")
    if model_factory_path:
        try:
            from fridge_agents.planning.night.extraction import NightTextExtractor

            module_name, separator, function_name = model_factory_path.partition(":")
            if (
                separator != ":"
                or not module_name
                or not function_name
                or ":" in function_name
            ):
                raise ValueError("模型工厂必须使用 模块:函数 格式")
            factory = getattr(importlib.import_module(module_name), function_name)
            if not callable(factory):
                raise TypeError("模型工厂不可调用")
            model_extractor = NightTextExtractor(factory())
        except Exception as exc:
            raise AgentFailure(
                "NIGHT_MODEL_CONFIG_INVALID", "夜间文本模型工厂配置无效"
            ) from exc

    return {
        "handler": build_night_handler(
            evidence_provider, model_extractor=model_extractor
        ),
        "commit": None,
        "reconcile": None,
    }
