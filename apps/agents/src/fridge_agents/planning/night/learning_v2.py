"""Deterministic evidence merge and learning projection for workflow ⑤."""

from collections import defaultdict
from datetime import date

from fridge_bridge.contracts import digest
from fridge_bridge.night_learning import (
    Axis,
    Event,
    Everyday,
    EvidenceChange,
    Feedback,
    LearningDelta,
    LearningView,
    MealRecord,
    Projection,
    RecordRef,
    ReviewedFeedback,
    Scope,
    Season,
    Seasonal,
    Stance,
    Target,
    scope_matches,
    season_of,
)

__all__ = [
    "Axis",
    "Event",
    "Everyday",
    "EvidenceChange",
    "Feedback",
    "LearningDelta",
    "LearningView",
    "MealRecord",
    "Projection",
    "RecordRef",
    "ReviewedFeedback",
    "Scope",
    "Season",
    "Seasonal",
    "Stance",
    "Target",
    "diff_view",
    "merge_revisions",
    "recompute",
    "scope_matches",
    "season_of",
]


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
