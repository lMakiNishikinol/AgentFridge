"""The user-visible occurrence is separate from a recipe's latest status."""

from datetime import date
from typing import Literal

from fridge_bridge.business import Text
from fridge_bridge.contracts import ID, digest
from fridge_bridge.night_learning import (
    Event,
    EvidenceChange,
    Feedback,
    MealRecord,
    RecordRef,
    Target,
)
from pydantic import Field, field_validator, model_validator
from sqlalchemy import select

from app.core.errors import AppError
from app.core.mutations import audit, mutate, require_version
from app.core.protocol import DTO
from app.core.security import new_id, utcnow
from app.night_learning.models import MealOccasion, NightPlanningContext
from app.night_learning.service import append_change, learning_state, revisions
from app.nutrition.schemas import past_date
from app.recipes.models import RecipeHistory


class OccasionInput(DTO):
    recipe_id: ID | None = None
    preparation_from: ID | None = None
    selection_reason: Text | None = None
    setting: Literal["home", "outside"] = "home"
    occurred_on: date | None = None

    @field_validator("occurred_on")
    @classmethod
    def actual_date(cls, value):
        return past_date(value) if value is not None else None


class OccasionData(OccasionInput):
    id: ID
    version: int
    preparation_id: ID | None
    actual_recipe: RecordRef | None


class ActivityInput(DTO):
    expected_version: int = Field(ge=0, strict=True)
    kind: Literal["prepared", "eaten", "evaluation"]
    tasted: bool = Field(default=False, strict=True)
    household_consensus: bool = Field(default=False, strict=True)
    feedback: Text | None = None
    taste: Literal["for", "against"] | None = None
    willingness: Literal["for", "against"] | None = None
    recipe_unchanged: bool = Field(default=False, strict=True)
    actual_changes: Text | None = None
    modification_mentioned: bool = Field(default=False, strict=True)
    planning_context_id: ID | None = None

    @model_validator(mode="after")
    def meaningful(self):
        if self.recipe_unchanged and self.actual_changes is not None:
            raise ValueError("原配方与实际改法不能同时确认")
        if (self.feedback or self.taste or self.willingness or self.household_consensus) and (
            self.kind != "evaluation"
        ):
            raise ValueError("评价必须作为独立业务事实")
        if self.kind == "evaluation" and not (self.feedback or self.taste or self.willingness):
            raise ValueError("填写至少一项评价，或跳过评价")
        return self


class OccasionCorrection(DTO):
    expected_version: int = Field(ge=0, strict=True)
    occurred_on: date | None

    @field_validator("occurred_on")
    @classmethod
    def actual_date(cls, value):
        return past_date(value) if value is not None else None


class OccasionDeletion(DTO):
    expected_version: int = Field(ge=0, strict=True)


class ActivityResult(DTO):
    occasion: OccasionData
    source: RecordRef | None = None
    deleted: bool = False


def occasion_data(row):
    return OccasionData(
        id=row.id,
        version=row.version,
        recipe_id=row.recipe_id,
        setting=row.setting,
        occurred_on=row.occurred_on,
        preparation_id=row.preparation_id,
        actual_recipe=row.actual_recipe["ref"] if row.actual_recipe else None,
    )


def get_occasion(db, household_id, occasion_id):
    row = db.get(MealOccasion, occasion_id)
    if row is None or row.household_id != household_id or row.deleted_at is not None:
        raise AppError(404, "NOT_FOUND", "找不到用餐记录")
    return row


def _recipe(db, household_id, recipe_id):
    if recipe_id is None:
        return None
    row = db.get(RecipeHistory, recipe_id)
    if row is None or row.household_id != household_id or row.deleted_at is not None:
        raise AppError(404, "NOT_FOUND", "找不到菜谱")
    return row


def create_occasion(sessions, principal, key, body: OccasionInput):
    def create(db, home):
        _recipe(db, home.id, body.recipe_id)
        source = get_occasion(db, home.id, body.preparation_from) if body.preparation_from else None
        if source is not None and (
            source.preparation_id is None
            or source.recipe_id != body.recipe_id
            or source.setting != body.setting
        ):
            raise AppError(409, "VERSION_CONFLICT", "原制作记录无法与这顿用餐关联")
        row = MealOccasion(
            id=new_id("meal"),
            household_id=home.id,
            recipe_id=body.recipe_id,
            setting=body.setting,
            occurred_on=body.occurred_on,
            preparation_id=source.preparation_id if source else None,
            actual_recipe=source.actual_recipe if source else None,
            version=0,
        )
        db.add(row)
        result = occasion_data(row).model_dump(mode="json")
        audit(db, principal, f"meal:{row.id}", None, result, body.selection_reason or "记录另一顿")
        return result

    return mutate(sessions, principal, key, "meal.create", body.model_dump(mode="json"), create)


def list_occasions(sessions, household_id, recipe_id, limit):
    with sessions() as db:
        query = select(MealOccasion).where(
            MealOccasion.household_id == household_id, MealOccasion.deleted_at.is_(None)
        )
        if recipe_id is not None:
            query = query.where(MealOccasion.recipe_id == recipe_id)
        query = query.order_by(
            MealOccasion.occurred_on.desc().nullsfirst(), MealOccasion.id.desc()
        ).limit(limit)
        return [occasion_data(row) for row in db.scalars(query)]


def _linked(db, row):
    return {
        key: change
        for key, change in revisions(db, row.household_id).items()
        if change.record is not None and change.record.occasion_id == row.id
    }


def _record_actual_recipe(db, meal, body):
    recipe = _recipe(db, meal.household_id, meal.recipe_id)
    if recipe is None:
        raise AppError(422, "VALIDATION_ERROR", "实际配方需要原菜谱依据")
    if body.recipe_unchanged:
        ref = RecordRef(record_id=recipe.id, revision=recipe.version)
    else:
        ref = RecordRef(record_id=new_id("actual"), revision=1)
    meal.actual_recipe = {
        "ref": ref.model_dump(mode="json"),
        "recipe_id": recipe.id,
        "original_version": recipe.version,
        "changes": body.actual_changes,
        "ingredients": recipe.ingredients,
        "steps": recipe.steps,
    }
    return ref


def _replace_recipe(record, ref, actual):
    targets = [
        item.model_copy(update={"recipe": actual}) if item.axis == "taste" else item
        for item in record.targets
    ]
    by_axis = {item.axis: item for item in targets}
    ratings = [
        item.model_copy(update={"target": by_axis[item.target.axis]}) for item in record.structured
    ]
    return MealRecord.model_validate(
        record.model_dump()
        | {
            "source": ref,
            "actual_recipe": actual,
            "targets": targets,
            "structured": ratings,
        }
    )


def _confirmed_event(db, row, principal, context_id):
    if context_id is None:
        return None
    ctx = db.get(NightPlanningContext, context_id)
    if (
        ctx is None
        or ctx.household_id != row.household_id
        or ctx.principal_id != principal.user_id
        or ctx.expires_at <= utcnow()
    ):
        raise AppError(403, "FORBIDDEN", "这顿饭的临时事件未授权")
    raw = ctx.evidence_context.get("event_scope")
    if raw is None:
        return None
    event = Event.model_validate(raw)
    if row.occurred_on is None or not (event.start_on <= row.occurred_on < event.end_before):
        raise AppError(409, "VERSION_CONFLICT", "实际用餐日不在已确认事件内")
    return event


def record_activity(sessions, principal, key, occasion_id, body: ActivityInput):
    def apply(db, home):
        row = get_occasion(db, home.id, occasion_id)
        require_version(row.version, body.expected_version, "meal")
        previous = _linked(db, row)
        state = learning_state(db, home.id)
        recipe_change = body.recipe_unchanged or body.actual_changes is not None
        if recipe_change:
            _record_actual_recipe(db, row, body)
        if body.kind == "prepared" and row.preparation_id is None:
            row.preparation_id = new_id("prep")
        if body.kind == "prepared" and row.setting == "outside":
            raise AppError(422, "VALIDATION_ERROR", "外食记录只接收食用及评价")
        subject = None if body.household_consensus else principal.user_id
        source_id = (
            "m_" + digest([row.id, body.kind, subject if body.kind == "evaluation" else None])[:40]
        )
        existing = previous.get(source_id)
        source = RecordRef(
            record_id=source_id, revision=existing.source.revision + 1 if existing else 1
        )
        recipe = _recipe(db, row.household_id, row.recipe_id)
        actual = RecordRef.model_validate(row.actual_recipe["ref"]) if row.actual_recipe else None
        label = recipe.name if recipe else "这顿饭"
        tasted = body.tasted or any(item.record.kind == "eaten" for item in previous.values())
        if body.taste is not None and not tasted:
            raise AppError(422, "VALIDATION_ERROR", "尝过以后再评价口味")
        targets, structured = [], []
        if body.kind == "evaluation":
            effort = Target(object_id=row.recipe_id or row.id, label=label, axis="effort")
            targets.append(effort)
            if body.willingness is not None:
                structured.append(Feedback(target=effort, stance=body.willingness))
            if tasted:
                taste = Target(
                    object_id=row.recipe_id or row.id, label=label, axis="taste", recipe=actual
                )
                targets.append(taste)
                if body.taste is not None:
                    structured.append(Feedback(target=taste, stance=body.taste))
        event_scope = _confirmed_event(db, row, principal, body.planning_context_id)
        record = MealRecord(
            source=source,
            occasion_id=row.id,
            preparation_id=row.preparation_id,
            **({"scope": event_scope} if event_scope is not None else {}),
            kind=body.kind,
            setting=row.setting,
            occurred_on=row.occurred_on,
            reported_at=utcnow(),
            household_consensus=body.household_consensus,
            subject_id=subject,
            tasted=tasted,
            actual_recipe=actual,
            targets=targets,
            structured=structured,
            feedback_text=body.feedback,
            modification_mentioned=body.modification_mentioned or body.actual_changes is not None,
        )
        if recipe_change:
            for record_id, entry in previous.items():
                if record_id != source_id:
                    ref = RecordRef(record_id=record_id, revision=entry.source.revision + 1)
                    revised = _replace_recipe(entry.record, ref, actual)
                    append_change(db, state, EvidenceChange(source=ref, record=revised))
        append_change(db, state, EvidenceChange(source=source, record=record))
        row.version += 1
        result = ActivityResult(occasion=occasion_data(row), source=source).model_dump(mode="json")
        audit(db, principal, f"meal:{row.id}", None, {"source": result["source"]}, "记录用餐")
        return result

    return mutate(
        sessions,
        principal,
        key,
        f"meal.activity:{occasion_id}",
        body.model_dump(mode="json"),
        apply,
    )


def change_occasion(sessions, principal, key, occasion_id, body, *, delete=False):
    def apply(db, home):
        row = get_occasion(db, home.id, occasion_id)
        require_version(row.version, body.expected_version, "meal")
        before = occasion_data(row).model_dump(mode="json")
        if delete:
            row.deleted_at = utcnow()
        else:
            row.occurred_on = body.occurred_on
        state = learning_state(db, home.id)
        for entry in _linked(db, row).values():
            ref = RecordRef(record_id=entry.source.record_id, revision=entry.source.revision + 1)
            after = (
                None
                if delete
                else entry.record.model_copy(
                    update={
                        "source": ref,
                        "occurred_on": row.occurred_on,
                    }
                )
            )
            append_change(db, state, EvidenceChange(source=ref, record=after))
        row.version += 1
        result = ActivityResult(occasion=occasion_data(row), deleted=delete).model_dump(mode="json")
        audit(db, principal, f"meal:{row.id}", before, None if delete else result, "更正用餐")
        return result

    action = "delete" if delete else "correct"
    return mutate(
        sessions,
        principal,
        key,
        f"meal.{action}:{occasion_id}",
        body.model_dump(mode="json"),
        apply,
    )
