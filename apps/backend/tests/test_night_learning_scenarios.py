"""Replay the ten V2 examples over PostgreSQL and C's computation/ranking code."""

from datetime import timedelta

import pytest
from fridge_bridge.night_learning import Event, LearningRead, MealLearningScope, RecordRef, Target
from sqlalchemy import select

from app.core.errors import AppError
from app.core.security import Principal, utcnow
from app.night_learning import meals, service
from app.night_learning.models import NightLearningOperation
from app.night_learning.runner import run_night
from app.nutrition.schemas import business_today
from app.recipes.models import RecipeHistory
from app.recipes.schemas import IntakeInput
from app.recipes.service import record_intake

pytestmark = pytest.mark.postgres


class Replay:
    def __init__(self, sessions, ids, compute, rank, question):
        self.sessions, self.compute, self.rank, self.question = sessions, compute, rank, question
        self.home = ids["first"]
        self.actor = ids["alice"]
        self.principal = Principal(
            self.actor,
            self.home,
            "session",
            "test",
            utcnow() + timedelta(hours=1),
        )
        self.day = business_today()
        self.seq = 0
        with sessions.begin() as db:
            db.add(
                RecipeHistory(
                    id="fish",
                    household_id=self.home,
                    name="蒸鱼",
                    ingredients=[{"name": "鱼"}],
                    steps=["清蒸"],
                )
            )

    def key(self):
        self.seq += 1
        return f"scenario-step-{self.seq}"

    def new(self, *, setting="home", day=None, reuse=None, reason=None):
        return meals.OccasionData.model_validate(
            meals.create_occasion(
                self.sessions,
                self.principal,
                self.key(),
                meals.OccasionInput(
                    recipe_id="fish",
                    setting=setting,
                    occurred_on=day or self.day,
                    preparation_from=reuse,
                    selection_reason=reason,
                ),
            )
        )

    def mark(self, meal, kind, **values):
        return meals.ActivityResult.model_validate(
            meals.record_activity(
                self.sessions,
                self.principal,
                self.key(),
                meal.id,
                meals.ActivityInput(
                    kind=kind,
                    expected_version=meal.version,
                    **values,
                ),
            )
        )

    def rate(self, meal, **values):
        return self.mark(meal, "evaluation", household_consensus=True, **values)

    def scope(self, scope=None, *, expires_at=None, **hints):
        scope = scope or MealLearningScope(planned_on=self.day)
        service.register_planning_context(
            self.sessions,
            household_id=self.home,
            task_id="task",
            principal_id=self.actor,
            context_id="ctx",
            scope=scope,
            expires_at=expires_at or utcnow() + timedelta(minutes=5),
            **hints,
        )
        return scope

    def read(self, scope=None, role="meal"):
        scope = scope or MealLearningScope(planned_on=self.day)
        return service.read_learning(
            self.sessions,
            self.home,
            "task",
            self.actor,
            role,
            LearningRead(
                context_id="ctx",
                expected_profile_version=0,
                planned_on=scope.planned_on,
                event=scope.event,
                subject_id=scope.subject_id,
            ),
        )

    def night(self, **kwargs):
        return run_night(self.sessions, self.home, self.compute, **kwargs)

    def intake(self):
        record_intake(
            self.sessions,
            self.principal,
            IntakeInput.model_validate(
                {
                    "recipe_id": None,
                    "name": "单独的外食摄入",
                    "consumed_on": self.day.isoformat(),
                    "portion": "1份",
                    "nutrition": {"basis": "actual_portion"},
                }
            ),
            self.key(),
        )


@pytest.fixture
def replay(database, identities, tmp_path):
    pytest.importorskip("fridge_agents")
    pytest.importorskip("langgraph")
    from fridge_agents.orchestration.checkpoints import FileCheckpointSaver
    from fridge_agents.planning.night.compute import build_night_compute
    from fridge_agents.planning.night.workflow_v2 import next_context_question, rank_feasible

    def structured_only(_schema, _prompt, _payload):
        raise AssertionError("This scenario uses explicit structured feedback only")

    return Replay(
        database,
        identities,
        build_night_compute(
            structured_only,
            structured_only,
            extraction_identity="extract-test",
            review_identity="review-test",
            checkpointer=FileCheckpointSaver(tmp_path),
        ),
        rank_feasible,
        next_context_question,
    )


def test_01_saved_but_ate_out(replay):
    for _ in range(4):
        replay.new()
    replay.intake()
    replay.night()
    replay.scope()
    result = replay.read()
    assert result.effective_dates == (replay.day,)
    assert result.preparation_count == 0 and not result.candidates


def test_02_prepared_without_rating(replay):
    replay.mark(replay.new(), "prepared")
    replay.night()
    replay.scope()
    result = replay.read()
    assert result.effective_dates == (replay.day,)
    assert result.preparation_count == 1 and not result.candidates


def test_03_choose_for_inventory(replay):
    replay.new(reason="先用掉青椒")
    replay.new(reason="青椒快过期了")
    first = replay.night()
    replay.scope()
    assert first.outcome == "no_change"
    assert not replay.read().candidates and not replay.read().effective_dates


def test_04_shared_preparation_and_distinct_tastes(replay):
    cooked = replay.mark(
        replay.new(day=replay.day - timedelta(days=3)),
        "prepared",
        recipe_unchanged=True,
    ).occasion
    reheated = replay.new(day=replay.day - timedelta(days=2), reuse=cooked.id)
    second = replay.new(day=replay.day - timedelta(days=1), reuse=cooked.id)
    replay.rate(reheated, tasted=True, taste="for")
    replay.rate(second, tasted=True, taste="for")
    remix = replay.new(reuse=cooked.id)
    replay.rate(remix, tasted=True, taste="for", actual_changes="加番茄改造")
    result = replay.night()
    replay.scope()
    assert result.effective_day_count == 4
    view = replay.read()
    assert view.preparation_count == 1 and len(view.candidates) == 1
    assert len(view.candidates[0].support) == 2
    assert view.candidates[0].target.recipe == cooked.actual_recipe


def test_05_missing_modification_detail(replay):
    result = replay.rate(
        replay.new(),
        tasted=True,
        taste="for",
        modification_mentioned=True,
    )
    replay.night()
    scope = replay.scope()
    frozen = service.freeze_workset(replay.sessions, replay.home)
    assert frozen is None
    with replay.sessions() as db:
        source = service.revisions(db, replay.home)[result.source.record_id].record
    assert source.actual_recipe is None and source.structured[0].target.recipe is None
    assert replay.question(
        taste_conflict=False,
        selected_subject=scope.subject_id,
        record=source,
        modification_matters=True,
    )[0].startswith("modification:")
    assert (
        replay.question(
            taste_conflict=False,
            selected_subject=scope.subject_id,
            record=source,
            modification_matters=False,
        )
        is None
    )


def test_06_negative_effort_preserves_taste_axis(replay):
    for _ in range(2):
        replay.rate(replay.new(), tasted=True, taste="for", willingness="against")
    replay.night()
    replay.scope()
    view = replay.read()
    taste = Target(object_id="fish", label="蒸鱼", axis="taste")
    effort = Target(object_id="fish", label="蒸鱼", axis="effort")
    candidates = [("three-pots", (effort, taste), 0.04), ("one-pot", (taste,), 0)]
    result = replay.rank(candidates, view, planned_for=replay.day)
    assert [row[0] for row in result] == ["one-pot", "three-pots"]
    assert result[0][1]["taste"] == result[1][1]["taste"] > 0
    assert result[1][1]["effort"] < 0


def test_07_conflict_then_confirmed_subject(replay):
    scope = replay.scope(taste_conflict=True)
    health = replay.read(scope, "health")
    assert replay.question(
        taste_conflict=health.taste_conflict, selected_subject=scope.subject_id
    ) == ("meal-taste-subject", "这顿按谁的口味做？")
    selected = replay.scope(MealLearningScope(planned_on=replay.day, subject_id=replay.actor))
    actual = service.planning_scope(replay.sessions, replay.home, "task", replay.actor, "ctx")
    assert actual == selected
    with pytest.raises(AppError, match="未授权"):
        replay.read(scope, "meal")


def test_08_outside_only_is_weak(replay):
    for _ in range(2):
        replay.rate(replay.new(setting="outside"), tasted=True, taste="for")
    replay.night()
    replay.scope()
    assert not replay.read().candidates
    replay.rate(replay.new(), tasted=True, taste="for")
    replay.night()
    assert replay.read().candidates


def test_09_event_revision_and_expiry(replay):
    ref = RecordRef(record_id="visitors", revision=1)
    scope = replay.scope(
        MealLearningScope(planned_on=replay.day, event=ref),
        event_scope=Event(ref=ref, start_on=replay.day, end_before=replay.day + timedelta(days=1)),
    )
    for _ in range(2):
        replay.rate(replay.new(), tasted=True, taste="for", planning_context_id="ctx")
    replay.night()
    assert replay.read(scope).candidates
    revised = replay.scope(
        MealLearningScope(
            planned_on=replay.day + timedelta(days=1),
            event=RecordRef(record_id="visitors", revision=2),
        )
    )
    assert not replay.read(revised).candidates
    replay.scope(revised, expires_at=utcnow() + timedelta(days=2))
    result = service.read_learning(
        replay.sessions,
        replay.home,
        "task",
        replay.actor,
        "meal",
        LearningRead(
            context_id="ctx",
            expected_profile_version=0,
            planned_on=revised.planned_on,
            event=revised.event,
        ),
        clock=lambda: utcnow() + timedelta(days=1),
    )
    assert not result.effective_dates


def test_10_correct_day_then_last_support_outcome_unknown(replay):
    a = replay.rate(replay.new(day=replay.day - timedelta(days=3)), tasted=True, taste="for")
    b = replay.rate(replay.new(day=replay.day - timedelta(days=2)), tasted=True, taste="for")
    replay.scope()
    replay.night()
    corrected = meals.ActivityResult.model_validate(
        meals.change_occasion(
            replay.sessions,
            replay.principal,
            replay.key(),
            a.occasion.id,
            meals.OccasionCorrection(expected_version=a.occasion.version, occurred_on=replay.day),
        )
    )
    filtered = replay.read()
    assert not filtered.candidates and replay.day in filtered.effective_dates
    replay.night()
    for vote in (corrected, b):
        meals.change_occasion(
            replay.sessions,
            replay.principal,
            replay.key(),
            vote.occasion.id,
            meals.OccasionDeletion(expected_version=vote.occasion.version),
            delete=True,
        )

    def lose_response(command):
        service.commit(replay.sessions, replay.home, command)
        raise TimeoutError("synthetic transport response loss after the real commit")

    result = replay.night(send=lose_response)
    assert result.retired_ids and result.effective_day_count == 0
    assert replay.night() is None and not replay.read().candidates
    with replay.sessions() as db:
        operations = list(db.scalars(select(NightLearningOperation)))
        assert len([op for op in operations if op.id == result.operation_id]) == 1
