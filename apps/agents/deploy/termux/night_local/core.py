"""⑤夜间偏好的纯 DTO 与确定性聚合实现。"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Literal

from fridge_bridge.business import Text, Version
from fridge_bridge.contracts import DTO, ID
from pydantic import AwareDatetime, Field, model_validator

PreferenceKey = Literal["food_preference", "meal_time", "cooking_preference"]
EvidenceKind = Literal[
    "recipe_accepted",
    "recipe_prepared",
    "recipe_eaten",
    "evaluation",
]


class PreferenceSignal(DTO):
    """一条结构化偏好候选；oppose 表示反对同一候选值。"""

    key: PreferenceKey
    value: Text
    stance: Literal["support", "oppose"] = "support"


class NightEvidence(DTO):
    """可信调用方提供的单条授权证据正文。"""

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


class InvalidatedPreference(DTO):
    """已纠正或撤回的推测墓碑。"""

    inference_id: ID
    key: PreferenceKey
    value: Text
    state: Literal["corrected", "withdrawn"]


class NightEvidenceBatch(DTO):
    """手机端消费的证据批。"""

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


class ScoredPreference(DTO):
    key: PreferenceKey
    value: Text
    support_evidence_ids: list[ID] = Field(min_length=1, max_length=30)
    oppose_evidence_ids: list[ID] = Field(max_length=30)
    score: Decimal = Field(ge=0)
    consistency: Decimal = Field(ge=0, le=1)
    support_count: int = Field(ge=0)
    oppose_count: int = Field(ge=0)


class PreferenceAggregation(DTO):
    effective_days: int = Field(ge=0)
    strong_evidence_count: int = Field(ge=0)
    weak_evidence_count: int = Field(ge=0)
    maturity_factor: Decimal = Field(ge=0, le=1)
    candidates: list[ScoredPreference] = Field(max_length=100)


@dataclass(frozen=True)
class PreferenceConfig:
    """聚合权重与家庭固定时区配置。"""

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


def _normalized_value(value: str) -> str:
    return " ".join(value.split()).casefold()


def _active_evidence(evidence: NightEvidence) -> bool:
    return evidence.state == "active" and evidence.valid


def aggregate_preferences(
    batch: NightEvidenceBatch,
    *,
    config: PreferenceConfig = DEFAULT_PREFERENCE_CONFIG,
) -> PreferenceAggregation:
    """按自然日、证据强弱和一致性聚合结构化偏好。"""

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

    stances: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    display_values: dict[tuple[str, str], str] = {}
    for item in active:
        for signal in item.structured_preferences:
            normalized = _normalized_value(signal.value)
            candidate = (signal.key, normalized)
            display_values.setdefault(candidate, signal.value)
            stances[(item.evidence_id, *candidate)].add(signal.stance)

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
