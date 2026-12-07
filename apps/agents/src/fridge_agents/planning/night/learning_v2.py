"""⑤ V2 的图内证据与投影。调用方提供单个家庭的可信事实及当前工作集。"""

from collections import defaultdict
from datetime import date
from typing import Annotated, Literal

from fridge_bridge.business import Text, Version
from fridge_bridge.contracts import ID, digest
from pydantic import AwareDatetime, Field, model_validator

from fridge_agents.planning.night.preferences import NightDTO

Axis = Literal["taste", "effort", "timing"]
Stance = Literal["for", "against"]
Season = Literal["spring", "summer", "autumn", "winter"]


class RecordRef(NightDTO):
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


def merge_revisions(current, changes):
    """保留墓碑。旧发生日的删除可生效，旧版本重放无法恢复已删记录。"""
    records = {}
    for raw in (*current, *changes):
        change = EvidenceChange.model_validate(raw)
        key = change.source.record_id
        old = records.get(key)
        if old is None or change.source.revision > old.source.revision:
            records[key] = change
        elif change.source.revision == old.source.revision and change != old:
            raise ValueError("同版本证据内容冲突")
    return tuple(records[key] for key in sorted(records))


def season_of(day):
    season = ("winter", "spring", "summer", "autumn")[(day.month % 12) // 3]
    return season, day.year + int(day.month == 12)


def scope_matches(scope, day, *, event=None):
    if isinstance(scope, Event):
        return scope.ref == event and scope.start_on <= day < scope.end_before
    return not isinstance(scope, Seasonal) or scope.season == season_of(day)[0]


def recompute(revisions, reviewed, *, as_of: date, event=None):
    records = {
        item.source.record_id: item.record
        for item in merge_revisions((), revisions)
        if item.record is not None
    }
    signals = defaultdict(list)
    effective, prepared = set(), set()
    accepted = defaultdict(list)
    for raw in reviewed:
        item = ReviewedFeedback.model_validate(raw)
        record = records.get(item.source.record_id)
        if record is None or record.source != item.source:
            continue
        feedback = item.feedback
        quote = feedback.evidence_quote
        if (
            not record.permits(feedback.target)
            or not quote
            or quote not in (record.feedback_text or "")
            or feedback.target.label not in quote
            or (
                feedback.reason_quote is not None and feedback.reason_quote not in quote
            )
        ):
            raise ValueError("复核信号缺少当前证据绑定")
        accepted[item.source.record_id].append(feedback)

    for key, record in records.items():
        day = record.occurred_on
        if day is None or day > as_of:
            continue
        feedback = [*record.structured, *accepted[key]]
        active_event = not isinstance(record.scope, Event) or (
            scope_matches(record.scope, as_of, event=event)
            and scope_matches(record.scope, day, event=event)
        )
        if record.kind in {"prepared", "eaten"} or (
            record.kind == "evaluation" and feedback and active_event
        ):
            effective.add(day)
        if record.kind == "prepared" and record.preparation_id is not None:
            prepared.add(record.preparation_id)
        if (
            record.subject_id is None and not record.household_consensus
        ) or not scope_matches(record.scope, as_of, event=event):
            continue
        if isinstance(record.scope, Seasonal) and season_of(day) != season_of(as_of):
            continue
        if isinstance(record.scope, Event) and not scope_matches(
            record.scope, day, event=event
        ):
            continue
        for item in feedback:
            candidate_id = digest(
                [
                    item.target.key,
                    record.scope.model_dump(mode="json"),
                    record.subject_id,
                ]
            )
            signals[candidate_id].append((record, item))

    candidates = []
    for candidate_id, entries in sorted(signals.items()):
        entries.sort(key=lambda pair: (pair[0].reported_at, pair[0].source.record_id))
        by_stance = {"for": {}, "against": {}}
        for record, item in entries:
            per_meal = by_stance[item.stance]
            old = per_meal.get(record.occasion_id)
            if old is None or old[0].setting == "outside" or record.setting == "home":
                per_meal[record.occasion_id] = (record, item)
        eligible = []
        for stance, group in by_stance.items():
            support = [
                entry
                for occasion, entry in group.items()
                if occasion not in by_stance["against" if stance == "for" else "for"]
            ]
            direct = [r.reported_at for r, _ in support if r.setting == "home"]
            if len(support) < 2 or not direct:
                continue
            opposed = [r.reported_at for r, f in entries if f.stance != stance]
            last_direct = max(direct)
            state = "paused" if opposed and last_direct <= max(opposed) else "active"
            eligible.append((last_direct, state, stance, support))
        if not eligible:
            continue
        _, state, stance, support = max(
            eligible, key=lambda item: (item[0], item[2] == "against")
        )
        record, item = support[0]
        candidates.append(
            Projection(
                candidate_id=candidate_id,
                target=item.target,
                scope=record.scope,
                subject_id=record.subject_id,
                state=state,
                stance=stance,
                season_cycle=season_of(as_of)[1]
                if isinstance(record.scope, Seasonal)
                else None,
                support=tuple(r.source for r, _ in support),
                reasons=tuple(
                    dict.fromkeys(f.reason_quote for _, f in support if f.reason_quote)
                ),
            )
        )
    return LearningView(
        effective_dates=tuple(sorted(effective)),
        preparation_count=len(prepared),
        candidates=tuple(candidates),
    )


def diff_view(old: LearningView, new: LearningView) -> LearningDelta:
    before = {item.candidate_id: item for item in old.candidates}
    after = {item.candidate_id: item for item in new.candidates}
    return LearningDelta(
        upserts=tuple(item for key, item in after.items() if before.get(key) != item),
        retire_ids=tuple(sorted(before.keys() - after.keys())),
        effective_dates=new.effective_dates
        if old.effective_dates != new.effective_dates
        else None,
        preparation_count=new.preparation_count
        if old.preparation_count != new.preparation_count
        else None,
    )
