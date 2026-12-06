"""Internal night-learning-1 types shared by the business service and agents."""

from datetime import date
from typing import Annotated, Literal

from pydantic import AwareDatetime, ConfigDict, Field, model_validator

from fridge_bridge.business import Text, Version
from fridge_bridge.contracts import DTO, ID, digest


class NightDTO(DTO):
    model_config = ConfigDict(revalidate_instances="always")


Axis = Literal["taste", "effort", "timing"]
Stance = Literal["for", "against"]
Season = Literal["spring", "summer", "autumn", "winter"]


class RecordRef(NightDTO):
    model_config = ConfigDict(frozen=True)

    record_id: ID
    revision: Version


class Everyday(NightDTO):
    kind: Literal["everyday"] = "everyday"


class Seasonal(NightDTO):
    kind: Literal["seasonal"] = "seasonal"
    season: Season


class Event(NightDTO):
    kind: Literal["event"] = "event"
    ref: RecordRef
    start_on: date
    end_before: date

    @model_validator(mode="after")
    def interval(self):
        if self.start_on >= self.end_before:
            raise ValueError("事件日期区间必须非空")
        return self


Scope = Annotated[Everyday | Seasonal | Event, Field(discriminator="kind")]


class Target(NightDTO):
    object_id: ID
    label: Text
    axis: Axis
    recipe: RecordRef | None = None

    @property
    def key(self):
        return (
            self.object_id,
            self.axis,
            (self.recipe.record_id, self.recipe.revision) if self.recipe else None,
        )


class Feedback(NightDTO):
    target: Target
    stance: Stance
    reason_quote: Text | None = None
    evidence_quote: Text | None = None


class MealRecord(NightDTO):
    source: RecordRef
    occasion_id: ID
    preparation_id: ID | None = None
    kind: Literal["accepted", "cancelled", "prepared", "eaten", "evaluation"]
    setting: Literal["home", "outside"]
    occurred_on: date | None = None
    reported_at: AwareDatetime
    scope: Scope = Field(default_factory=Everyday)
    subject_id: ID | None = None
    household_consensus: bool = Field(default=False, strict=True)
    tasted: bool = Field(default=False, strict=True)
    feedback_text: Text | None = None
    targets: list[Target] = Field(default_factory=list, max_length=30)
    structured: list[Feedback] = Field(default_factory=list, max_length=30)
    modification_mentioned: bool = Field(default=False, strict=True)
    actual_recipe: RecordRef | None = None

    @model_validator(mode="after")
    def evidence(self):
        if self.subject_id is not None and self.household_consensus:
            raise ValueError("个人反馈与已确认家庭共识需分别记录")
        if len({target.key for target in self.targets}) != len(self.targets):
            raise ValueError("记录中的评价对象必须唯一")
        if any(
            target.recipe and target.recipe != self.actual_recipe
            for target in self.targets
        ):
            raise ValueError("评价必须绑定实际制作配方修订")
        if any(not self.permits(item.target) for item in self.structured):
            raise ValueError("结构化评价缺少合法对象或试吃依据")
        if any(
            item.evidence_quote is not None or item.reason_quote is not None
            for item in self.structured
        ):
            raise ValueError("结构化评价不接受未经复核的引文")
        return self

    def permits(self, target):
        return (
            target in self.targets
            and self.kind == "evaluation"
            and (target.axis != "taste" or self.tasted)
        )


class EvidenceChange(NightDTO):
    source: RecordRef
    record: MealRecord | None = None

    @model_validator(mode="after")
    def binding(self):
        if self.record is not None and self.record.source != self.source:
            raise ValueError("变更与记录版本不一致")
        return self


class ReviewedFeedback(NightDTO):
    source: RecordRef
    feedback: Feedback


class Projection(NightDTO):
    candidate_id: ID
    target: Target
    scope: Scope
    subject_id: ID | None
    support: tuple[RecordRef, ...]
    reasons: tuple[Text, ...] = ()
    state: Literal["active", "paused"]
    stance: Stance = "for"
    season_cycle: int | None = None


class LearningView(NightDTO):
    effective_dates: tuple[date, ...] = ()
    preparation_count: int = Field(default=0, ge=0, strict=True)
    candidates: tuple[Projection, ...] = ()


class LearningDelta(NightDTO):
    upserts: tuple[Projection, ...] = ()
    retire_ids: tuple[ID, ...] = ()
    effective_dates: tuple[date, ...] | None = None
    preparation_count: int | None = Field(default=None, ge=0, strict=True)

    @property
    def changed(self):
        return bool(
            self.upserts
            or self.retire_ids
            or self.effective_dates is not None
            or self.preparation_count is not None
        )


def season_of(day):
    season = ("winter", "spring", "summer", "autumn")[(day.month % 12) // 3]
    return season, day.year + int(day.month == 12)


def scope_matches(scope, day, *, event=None):
    if isinstance(scope, Event):
        return scope.ref == event and scope.start_on <= day < scope.end_before
    return not isinstance(scope, Seasonal) or scope.season == season_of(day)[0]


def active_projections(view, day, *, event=None, subject_id=None):
    return [
        item
        for item in view.candidates
        if item.state == "active"
        and (item.subject_id is None or item.subject_id == subject_id)
        and scope_matches(item.scope, day, event=event)
        and (item.season_cycle is None or item.season_cycle == season_of(day)[1])
    ]


class MealLearningScope(NightDTO):
    """由授权调用层给出已确认的本餐日期、事件与评价主体。"""

    planned_on: date
    event: RecordRef | None = None
    subject_id: ID | None = None
    priority: Literal["effort", "taste", "timing"] = "effort"


class LearningRead(NightDTO):
    context_id: ID
    expected_profile_version: Version
    planned_on: date
    event: RecordRef | None = None
    subject_id: ID | None = None


class LearningReadResult(LearningView):
    context_id: ID
    profile_version: Version
    learning_version: Version
    retired_ids: tuple[ID, ...] = ()
    taste_conflict: bool = Field(default=False, strict=True)
    modification: MealRecord | None = None
    modification_matters: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def current_candidates(self):
        ids = [row.candidate_id for row in self.candidates]
        if len(ids) != len(set(ids)) or set(ids).intersection(self.retired_ids):
            raise ValueError("学习视图候选重复或已失效")
        return self


class NightLearningCommit(NightDTO):
    contract_version: Literal["night-learning-1"] = "night-learning-1"
    operation_id: ID
    batch_id: ID
    snapshot_ref: ID
    expected_profile_version: Version
    expected_learning_version: Version
    delta: LearningDelta | None

    @model_validator(mode="after")
    def nonempty_delta(self):
        if self.delta is not None and not self.delta.changed:
            raise ValueError("无变化应使用 delta: null")
        return self

    def request_digest(self):
        return digest(self.model_dump(mode="json"))


class NightLearningReceipt(NightDTO):
    contract_version: Literal["night-learning-1"] = "night-learning-1"
    operation_id: ID
    batch_id: ID
    outcome: Literal["changed", "no_change"]
    profile_version: Version
    learning_version: Version
    retired_ids: tuple[ID, ...]
    effective_dates: tuple[date, ...]
    effective_day_count: int = Field(ge=0, strict=True)

    def verify(self, command):
        changed = command.delta is not None
        if (
            self.operation_id != command.operation_id
            or self.batch_id != command.batch_id
            or self.profile_version != command.expected_profile_version
            or self.learning_version != command.expected_learning_version + int(changed)
            or self.outcome != ("changed" if changed else "no_change")
            or set(self.retired_ids) != set(command.delta.retire_ids if changed else ())
            or len(set(self.effective_dates)) != len(self.effective_dates)
            or self.effective_day_count != len(self.effective_dates)
            or (
                changed
                and command.delta.effective_dates is not None
                and set(self.effective_dates) != set(command.delta.effective_dates)
            )
        ):
            raise ValueError("学习事务回执与原请求不匹配")
        return self


class FrozenNightWorkset(NightDTO):
    batch_id: ID
    snapshot_ref: ID
    household_id: ID
    cursor_from: int = Field(ge=0, strict=True)
    cursor_to: int = Field(ge=0, strict=True)
    profile_version: Version
    learning_version: Version
    expires_at: AwareDatetime
    as_of: date
    current: tuple[EvidenceChange, ...]
    changes: tuple[EvidenceChange, ...]
    reviewed: tuple[ReviewedFeedback, ...]
    previous: LearningView
    events: tuple[RecordRef, ...] = ()


class NightLearningComputation(NightDTO):
    snapshot_ref: ID
    reviewed: tuple[ReviewedFeedback, ...]
    delta: LearningDelta | None


class NightConsumption(NightDTO):
    context_id: ID
    profile_version: Version
    learning_version: Version
    candidate_ids: tuple[ID, ...] = ()


class NightComputeRequest(NightDTO):
    contract_version: Literal["night-learning-1"]
    context_id: ID
    task_id: ID
    workset: FrozenNightWorkset
