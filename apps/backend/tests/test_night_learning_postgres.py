from datetime import timedelta

import pytest
from fridge_bridge.night_learning import (
    LearningDelta,
    LearningRead,
    MealLearningScope,
    NightConsumption,
    NightLearningComputation,
    Projection,
)
from sqlalchemy import select

from app.core.errors import AppError
from app.core.security import Principal, utcnow
from app.night_learning import meals, service
from app.night_learning.models import NightLearningOperation, NightLearningState
from app.nutrition.schemas import business_today
from app.recipes.models import RecipeHistory

pytestmark = pytest.mark.postgres


def setup(sessions, identities):
    who = Principal(
        identities["alice"],
        identities["first"],
        "test-session",
        "csrf",
        utcnow() + timedelta(hours=1),
    )
    with sessions.begin() as db:
        db.add(
            RecipeHistory(
                id="test-fish",
                household_id=who.household_id,
                name="蒸鱼",
                ingredients=[{"name": "鱼"}],
                steps=["清蒸"],
            )
        )
    return who


def occurrence(sessions, who, key, *, from_meal=None):
    return meals.OccasionData.model_validate(
        meals.create_occasion(
            sessions,
            who,
            key,
            meals.OccasionInput(
                recipe_id="test-fish",
                occurred_on=business_today(),
                preparation_from=from_meal,
            ),
        )
    )


def activity(sessions, who, key, meal, kind, **values):
    return meals.ActivityResult.model_validate(
        meals.record_activity(
            sessions,
            who,
            key,
            meal.id,
            meals.ActivityInput(expected_version=meal.version, kind=kind, **values),
        )
    )


def test_real_occurrences_replay_edit_and_delete(database, identities):
    who = setup(database, identities)
    first = occurrence(database, who, "new-first")
    assert occurrence(database, who, "new-first") == first
    cooked = activity(database, who, "prepared", first, "prepared")
    second = occurrence(database, who, "new-second", from_meal=first.id)
    assert second.id != first.id
    assert second.preparation_id == cooked.occasion.preparation_id
    one = activity(
        database, who, "eval-first", cooked.occasion, "evaluation", tasted=True, taste="for"
    )
    two = activity(database, who, "eval-second", second, "evaluation", tasted=True, taste="for")
    correction = activity(
        database,
        who,
        "actual",
        one.occasion,
        "evaluation",
        tasted=True,
        taste="for",
        actual_changes="改为空炸",
    )
    assert correction.source.record_id == one.source.record_id
    assert correction.source.revision == one.source.revision + 1
    assert correction.occasion.actual_recipe is not None
    with database() as db:
        rows = service.revisions(db, who.household_id)
        assert rows[one.source.record_id].record.actual_recipe == correction.occasion.actual_recipe
        assert rows[two.source.record_id].record.actual_recipe is None
    meals.change_occasion(
        database,
        who,
        "delete-second",
        second.id,
        meals.OccasionDeletion(expected_version=two.occasion.version),
        delete=True,
    )
    with database() as db:
        rows = service.revisions(db, who.household_id)
        assert rows[two.source.record_id].record is None
        assert rows[two.source.record_id].source.revision == two.source.revision + 1


def test_t07_last_evidence_zero_receipt_replay_and_read_filter(database, identities):
    who = setup(database, identities)
    home = who.household_id
    first, second = (occurrence(database, who, key) for key in ("meal-one", "meal-two"))
    a, b = (
        activity(
            database,
            who,
            f"vote-{index}",
            meal,
            "evaluation",
            tasted=True,
            taste="for",
            household_consensus=True,
        )
        for index, meal in enumerate((first, second))
    )
    frozen = service.freeze_workset(database, home)
    assert service.freeze_workset(database, home) == frozen
    record = frozen.changes[0].record
    candidate = Projection(
        candidate_id="fish",
        target=record.targets[-1],
        scope=record.scope,
        subject_id=None,
        support=(a.source, b.source),
        state="active",
    )
    initial = service.record_computation(
        database,
        home,
        frozen.batch_id,
        NightLearningComputation(
            snapshot_ref=frozen.snapshot_ref,
            reviewed=(),
            delta=LearningDelta(upserts=(candidate,), effective_dates=(business_today(),)),
        ),
    )
    receipt = service.commit(database, home, initial)
    assert receipt.profile_version == 0 and receipt.learning_version == 1
    scope = MealLearningScope(planned_on=business_today())
    service.register_planning_context(
        database,
        household_id=home,
        task_id="task",
        principal_id=who.user_id,
        context_id="ctx",
        scope=scope,
        expires_at=utcnow() + timedelta(minutes=5),
    )
    read = LearningRead(context_id="ctx", expected_profile_version=0, planned_on=scope.planned_on)
    assert service.read_learning(database, home, "task", who.user_id, "meal", read).candidates
    with pytest.raises(AppError, match="未授权"):
        service.read_learning(database, home, "wrong-task", who.user_id, "meal", read)
    for index, item in enumerate((a, b)):
        meals.change_occasion(
            database,
            who,
            f"delete-{index}",
            item.occasion.id,
            meals.OccasionDeletion(expected_version=item.occasion.version),
            delete=True,
        )
    masked = service.read_learning(database, home, "task", who.user_id, "meal", read)
    assert not masked.candidates and masked.retired_ids == ("fish",) and not masked.effective_dates
    with pytest.raises(AppError, match="偏好已变化"):
        service.validate_consumption(
            database,
            home,
            "task",
            who.user_id,
            NightConsumption(
                context_id="ctx",
                profile_version=0,
                learning_version=1,
                candidate_ids=("fish",),
            ),
        )
    frozen = service.freeze_workset(database, home)
    assert all(item.record is None for item in frozen.changes)
    clear = service.record_computation(
        database,
        home,
        frozen.batch_id,
        NightLearningComputation(
            snapshot_ref=frozen.snapshot_ref,
            reviewed=(),
            delta=LearningDelta(retire_ids=("fish",), effective_dates=()),
        ),
    )
    result = service.commit(database, home, clear)
    assert result.retired_ids == ("fish",)
    assert result.effective_day_count == 0 and result.learning_version == 2
    assert service.reconcile(database, home, clear.operation_id, clear.request_digest()) == result
    assert service.commit(database, home, clear) == result
    with pytest.raises(AppError, match="另一请求"):
        service.reconcile(database, home, clear.operation_id, "0" * 64)
    with database() as db:
        assert len(list(db.scalars(select(NightLearningOperation)))) == 2
        state = db.get(NightLearningState, home)
        assert state.consumed_cursor == state.source_cursor


def test_no_change_advances_cursor_but_stale_snapshot_cannot_write(database, identities):
    who = setup(database, identities)
    home = who.household_id
    row = occurrence(database, who, "another")
    frozen = service.freeze_workset(database, home)
    command = service.record_computation(
        database,
        home,
        frozen.batch_id,
        NightLearningComputation(
            snapshot_ref=frozen.snapshot_ref,
            reviewed=(),
            delta=None,
        ),
    )
    activity(database, who, "prepare", row, "prepared")
    with pytest.raises(AppError, match="已变化"):
        service.commit(database, home, command)
    assert service.reconcile(database, home, command.operation_id, command.request_digest()) is None
    latest = service.freeze_workset(database, home)
    updated = service.record_computation(
        database,
        home,
        latest.batch_id,
        NightLearningComputation(
            snapshot_ref=latest.snapshot_ref,
            reviewed=(),
            delta=None,
        ),
    )
    receipt = service.commit(database, home, updated)
    assert receipt.outcome == "no_change" and receipt.learning_version == 0
    with database() as db:
        state = db.get(NightLearningState, home)
        assert state.consumed_cursor == latest.cursor_to == 1
