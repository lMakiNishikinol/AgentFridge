"""A 的夜间 V2 场景。业务事实和结构化模型使用合成输入。"""

from datetime import UTC, date, datetime

import pytest
from fridge_agents.orchestration.checkpoints import FileCheckpointSaver
from fridge_agents.planning.night.learning_v2 import (
    Event,
    EvidenceChange,
    Feedback,
    MealRecord,
    RecordRef,
    Seasonal,
    Target,
    diff_view,
    merge_revisions,
    recompute,
)
from fridge_agents.planning.night.signals_v2 import build_signal_graph
from fridge_agents.planning.night.workflow_v2 import (
    build_learning_graph,
    build_recompute_graph,
    next_context_question,
    rank_feasible,
)


def test_mixed_batch_rechecks_current_revisions_before_combining():
    old = change("old-text", text="鱼好吃")
    made = change("made", kind="prepared", preparation_id="pot")
    text_row = change("new-text", text="鱼好吃")
    rating = change("rating")
    delete = EvidenceChange(source=RecordRef(record_id="old-text", revision=2))

    def extract(schema, prompt, data):
        assert len(data["evidence"]) == 1
        return {
            "items": [
                {
                    "evidence_handle": data["evidence"][0]["evidence_handle"],
                    "target_quote": "鱼",
                    "evidence_quote": "鱼好吃",
                    "axis": "taste",
                    "stance": "for",
                    "scope_hint": "this_meal",
                }
            ]
        }

    def review(schema, prompt, data):
        return {
            "items": [
                {
                    "claim_handle": row["claim_handle"],
                    "verdict": "accept",
                    "reason": "grounded",
                }
                for row in data["claims"]
            ]
        }

    result = (
        build_learning_graph(extract, review)
        .compile()
        .invoke(
            {
                "current": [old.model_dump(mode="json")],
                "changes": [
                    item.model_dump(mode="json")
                    for item in (made, text_row, rating, delete)
                ],
                "reviewed": [],
                "previous": {},
                "as_of": DAY.isoformat(),
                "extraction_invocation_id": "extract",
                "review_invocation_id": "review",
            }
        )
    )
    assert result["view"]["preparation_count"] == 1
    assert result["view"]["candidates"][0]["support"] == [
        text_row.source.model_dump(mode="json"),
        rating.source.model_dump(mode="json"),
    ]


DAY = date(2026, 12, 5)
FISH = Target(
    object_id="fish",
    label="鱼",
    axis="taste",
    recipe=RecordRef(record_id="recipe-fish", revision=1),
)
MEAL = Target(object_id="fish-meal", label="三口锅", axis="effort")


def change(
    key,
    *,
    occasion=None,
    revision=1,
    kind="evaluation",
    day=DAY,
    setting="home",
    target=FISH,
    stance="for",
    reported=5,
    text=None,
    household_consensus=True,
    **updates,
):
    source = RecordRef(record_id=key, revision=revision)
    record = MealRecord(
        source=source,
        occasion_id=occasion or key,
        kind=kind,
        setting=setting,
        occurred_on=day,
        reported_at=datetime(2026, 12, reported, tzinfo=UTC),
        tasted=target.axis == "taste" and kind == "evaluation",
        actual_recipe=target.recipe,
        targets=[target],
        feedback_text=text,
        household_consensus=household_consensus,
        structured=[Feedback(target=target, stance=stance)]
        if kind == "evaluation" and text is None
        else [],
        **updates,
    )
    return EvidenceChange(source=source, record=record)


def view(*items, reviewed=(), day=DAY, event=None):
    return recompute(items, reviewed, as_of=day, event=event)


def test_collection_and_preparation_without_rating():
    saves = [change(f"saved-{i}", kind="accepted") for i in range(4)]
    assert view(*saves).effective_dates == ()
    prepared = change("made", kind="prepared", preparation_id="pot")
    state = view(*saves, prepared)
    assert state.effective_dates == (DAY,)
    assert state.preparation_count == 1 and not state.candidates


def test_same_occasion_counts_once_and_takeout_needs_home_direct():
    one = change("a", occasion="same-pot-lunch", setting="outside")
    dupe = change("b", occasion="same-pot-lunch")
    assert not view(one, dupe).candidates
    outside = change("c", setting="outside")
    assert not view(one, outside).candidates
    assert len(view(one, dupe, outside).candidates[0].support) == 2


def test_unknown_speaker_never_becomes_household_consensus():
    records = [change(key, household_consensus=False) for key in ("first", "second")]
    state = view(*records)
    assert state.effective_dates == (DAY,)
    assert not state.candidates


def test_effort_only_negative_feedback_moves_work_heavy_option_down():
    loss = [
        change(key, target=MEAL, stance="against")
        for key in ("too-much-work-1", "too-much-work-2")
    ]
    fish = [change(key) for key in ("fish-liked-1", "fish-liked-2")]
    learned = view(*loss, *fish)
    options = [("three-pots", (FISH, MEAL), 0.04), ("one-pot", (FISH,), 0)]
    assert [row[0] for row in rank_feasible(options, learned, planned_for=DAY)] == [
        "one-pot",
        "three-pots",
    ]
    assert {p.target.axis: p.stance for p in learned.candidates} == {
        "taste": "for",
        "effort": "against",
    }


def test_expired_event_rating_exits_effective_dates_but_independent_actions_stay():
    end = date(2026, 12, 6)
    scope = Event(
        ref=RecordRef(record_id="dinner", revision=1), start_on=DAY, end_before=end
    )
    rating = change("event-rating", scope=scope)
    old = view(rating, event=scope.ref)
    assert old.effective_dates == (DAY,)
    assert diff_view(old, view(rating, day=end, event=scope.ref)).effective_dates == ()
    for kind in ("prepared", "eaten"):
        assert view(
            rating, change(kind, scope=scope, kind=kind), day=end
        ).effective_dates == (DAY,)


def test_one_pot_multiple_meals_and_modified_recipe_separate():
    made = change(
        "cooked", kind="prepared", day=date(2026, 11, 29), preparation_id="pot"
    )
    monday = change("monday", day=date(2026, 11, 30), preparation_id="pot")
    wed = change("wed", day=date(2026, 12, 2), preparation_id="pot")
    changed_recipe = FISH.model_copy(
        update={"recipe": RecordRef(record_id="recipe-fish", revision=2)}
    )
    remix = change("remix", day=date(2026, 12, 3), target=changed_recipe)
    state = view(made, monday, wed, remix)
    assert state.preparation_count == 1
    assert state.effective_dates == tuple(
        item.record.occurred_on for item in (made, monday, wed, remix)
    )
    assert state.candidates[0].support == (monday.source, wed.source)
    assert state.candidates[0].target.recipe.revision == 1


def test_reverse_signal_pauses_and_withdrawal_reorders_then_zero():
    pos = [change(f"positive-{i}") for i in range(4)]
    negative = change("new-negative", stance="against", reported=6)
    ready = view(*pos)
    paused = view(*pos, negative)
    assert paused.candidates[0].state == "paused"
    options = [("alternative", (), 0.04), ("fish", (FISH,), 0)]
    assert [item[0] for item in rank_feasible(options, ready, planned_for=DAY)] == [
        "fish",
        "alternative",
    ]
    assert [item[0] for item in rank_feasible(options, paused, planned_for=DAY)] == [
        "alternative",
        "fish",
    ]
    later = change("new-direct", reported=7)
    assert view(*pos, negative, later).candidates[0].state == "active"
    deleted = [
        EvidenceChange(source=RecordRef(record_id=row.source.record_id, revision=2))
        for row in pos
    ]
    cleared = view(*pos, *deleted)
    delta = diff_view(ready, cleared)
    assert delta.retire_ids == (ready.candidates[0].candidate_id,)
    assert delta.effective_dates == () and delta.changed
    assert diff_view(cleared, cleared).changed is False


def test_actual_date_correction_and_tombstone_for_old_record():
    unknown = change("old", day=None)
    assert view(unknown).effective_dates == ()
    corrected = change("old", revision=2, day=date(2026, 10, 1), reported=6)
    consumed = change("eaten", kind="eaten", day=date(2026, 10, 1))
    graph = build_recompute_graph().compile()
    state = {
        "current": [unknown.model_dump(mode="json")],
        "changes": [corrected.model_dump(mode="json")],
        "reviewed": [],
        "previous": {},
        "as_of": DAY.isoformat(),
    }
    result = graph.invoke(state)
    assert result["delta"]["effective_dates"] == ["2026-10-01"]
    delete = EvidenceChange(source=RecordRef(record_id="old", revision=3))
    assert view(
        *merge_revisions((unknown, corrected), (delete, corrected)), consumed
    ).effective_dates == (date(2026, 10, 1),)


def test_scope_redirect_and_one_time_question():
    scope = Event(
        ref=RecordRef(record_id="guests", revision=1),
        start_on=DAY,
        end_before=date(2026, 12, 6),
    )
    a, b = [change(key, scope=scope) for key in ("a", "b")]
    assert view(a, b, event=scope.ref).candidates
    assert not view(a, b, event=scope.ref.model_copy(update={"revision": 2})).candidates
    assert not view(a, b, day=date(2026, 12, 6), event=scope.ref).candidates
    winter = [change(key, scope=Seasonal(season="winter")) for key in ("a", "b")]
    assert view(*winter, day=date(2027, 1, 8)).candidates
    assert not view(*winter, day=date(2027, 12, 8)).candidates
    record = change("modified", target=MEAL, modification_mentioned=True).record
    assert (
        next_context_question(taste_conflict=True, selected_subject=None)[0]
        == "meal-taste-subject"
    )
    key, _ = next_context_question(
        taste_conflict=True,
        selected_subject="person",
        record=record,
        modification_matters=True,
    )
    assert (
        next_context_question(
            taste_conflict=True,
            selected_subject="person",
            record=record,
            modification_matters=True,
            asked={key},
        )
        is None
    )


def test_independent_review_retry_and_split_axes(tmp_path):
    phrase = "鱼好吃，但要洗三口锅"
    row = change("text", text=phrase).record.model_copy(
        update={"targets": [FISH, MEAL]}
    )
    calls = []

    def extract(schema, prompt, data):
        calls.append("extract")
        return {
            "items": [
                {
                    "evidence_handle": "0",
                    "target_quote": "鱼",
                    "axis": "taste",
                    "stance": "for",
                    "evidence_quote": "鱼好吃",
                    "scope_hint": "this_meal",
                },
                {
                    "evidence_handle": "0",
                    "target_quote": "三口锅",
                    "axis": "effort",
                    "stance": "against",
                    "evidence_quote": "要洗三口锅",
                    "reason_quote": "要洗三口锅",
                    "scope_hint": "this_meal",
                },
                {
                    "evidence_handle": "0",
                    "target_quote": "鱼",
                    "axis": "taste",
                    "stance": "for",
                    "evidence_quote": "鱼太咸",
                    "scope_hint": "unclear",
                },
            ]
        }

    def review(schema, prompt, data):
        calls.append("review")
        if calls.count("review") == 1:
            raise RuntimeError("provider unavailable")
        assert len(data["claims"]) == 2
        return {
            "items": [
                {
                    "claim_handle": item["claim_handle"],
                    "verdict": "accept",
                    "reason": "grounded",
                }
                for item in data["claims"]
            ]
        }

    def graph():
        return build_signal_graph(extract, review).compile(
            checkpointer=FileCheckpointSaver(tmp_path)
        )

    config = {"configurable": {"thread_id": "batch-1"}}
    data = {
        "records": [row.model_dump(mode="json")],
        "extraction_invocation_id": "extract",
        "review_invocation_id": "review",
    }
    with pytest.raises(RuntimeError, match="provider unavailable"):
        graph().invoke(data, config)
    recovered = graph().invoke(None, config)
    assert calls == ["extract", "review", "review"]
    assert [
        (item["feedback"]["target"]["axis"], item["feedback"]["stance"])
        for item in recovered["signals"]
    ] == [("taste", "for"), ("effort", "against")]
    assert (
        view(
            change("prior"),
            EvidenceChange(source=row.source, record=row),
            reviewed=recovered["signals"],
        )
        .candidates[0]
        .target
        == FISH
    )
    with pytest.raises(ValueError, match="不同调用身份"):
        build_signal_graph(extract, review).compile().invoke(
            {**data, "review_invocation_id": "extract"}
        )
