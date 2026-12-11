from decimal import Decimal

from sqlalchemy import select

from app.core.errors import AppError
from app.core.mutations import audit, mutate, require_version
from app.core.pagination import cursor_scope, decode_page, encode_page
from app.core.security import new_id, utcnow
from app.night_learning.service import project_legacy_intake
from app.nutrition.schemas import NUTRIENTS, UNITS, Nutrition
from app.recipes import repository
from app.recipes.models import Intake, RecipeHistory
from app.recipes.schemas import (
    IntakeData,
    IntakePage,
    IntakeSummary,
    NutrientTotal,
    RecipeData,
    RecipePage,
)
from app.sessions.models import Household


def recipe_data(row):
    return RecipeData(
        **{name: getattr(row, name) for name in RecipeData.model_fields if name != "photo_url"}
    )


def intake_data(row):
    return IntakeData(**{name: getattr(row, name) for name in IntakeData.model_fields})


def require_row(row):
    if row is None:
        raise AppError(404, "NOT_FOUND", "资源不存在")
    return row


def list_recipes(session_factory, household_id, query):
    scope = cursor_scope(household_id, "recipes", [query.q, query.status])
    after = decode_page(query.cursor, scope)
    with session_factory() as db:
        version = db.scalar(select(Household.recipes_version).where(Household.id == household_id))
        stmt = repository.recipes_query(household_id, query)
        if after:
            stmt = stmt.where(RecipeHistory.id > after)
        rows = db.scalars(stmt.order_by(RecipeHistory.id).limit(query.limit + 1)).all()
        return RecipePage(
            recipes_version=version,
            items=[recipe_data(r) for r in rows[: query.limit]],
            next_cursor=encode_page(rows[query.limit - 1].id, scope)
            if len(rows) > query.limit
            else None,
        )


def get_recipe(session_factory, household_id, recipe_id):
    with session_factory() as db:
        return recipe_data(require_row(repository.recipe(db, household_id, recipe_id)))


def change_recipe(session_factory, principal, recipe_id, body, key, action):
    def apply(db, home):
        row = require_row(repository.recipe(db, home.id, recipe_id))
        require_version(row.version, body.expected_version, "recipe")
        before = recipe_data(row).model_dump(mode="json")
        if action == "correct":
            row.name, row.description = body.name, body.description
            if body.status is not None:
                row.status = body.status
        elif action == "feedback":
            # A user's status correction is independent of any intake or inferred preference.
            row.status = body.status
        elif action == "delete":
            row.deleted_at = utcnow()
        row.version += 1
        row.updated_at = utcnow()
        home.recipes_version += 1
        after = recipe_data(row).model_dump(mode="json")
        audit(
            db,
            principal,
            f"recipe:{row.id}",
            before,
            after if action != "delete" else None,
            body.reason,
        )
        return {
            "item": after,
            "deleted": action == "delete",
            "recipes_version": home.recipes_version,
        }

    return mutate(
        session_factory,
        principal,
        key,
        f"recipe.{action}:{recipe_id}",
        body.model_dump(mode="json"),
        apply,
    )


def intake_values(db, household_id, body, *, existing_recipe_id=None):
    if body.recipe_id:
        # A correction can retain its historical source after that recipe is soft deleted.
        require_row(
            repository.recipe(
                db,
                household_id,
                body.recipe_id,
                include_deleted=body.recipe_id == existing_recipe_id,
            )
        )
    # These numbers describe this actual portion, never a silent scaling of recipe nutrition.
    values = body.model_dump(exclude={"nutrition", "expected_version", "reason"})
    values["nutrition"] = Nutrition(
        **{name: getattr(body.nutrition, name) for name in NUTRIENTS},
        basis=f"本次实际食用：{body.portion}",
        basis_kind="actual_portion",
        source="user_explicit",
    ).model_dump()
    values["origin"] = "recipe" if body.recipe_id else "outside"
    return values


def record_intake(session_factory, principal, body, key):
    def apply(db, home):
        values = intake_values(db, home.id, body)
        row = Intake(
            id=new_id("intake"), household_id=home.id, recorded_by=principal.user_id, **values
        )
        db.add(row)
        db.flush()
        home.recipes_version += 1
        project_legacy_intake(db, home, row)
        after = intake_data(row).model_dump(mode="json")
        audit(db, principal, f"intake:{row.id}", None, after, "记录实际食用")
        return {"item": after, "recipes_version": home.recipes_version}

    return mutate(
        session_factory, principal, key, "intake.create", body.model_dump(mode="json"), apply
    )


def change_intake(session_factory, principal, intake_id, body, key, delete=False):
    def apply(db, home):
        row = require_row(repository.intake(db, home.id, intake_id))
        require_version(row.version, body.expected_version, "intake")
        before = intake_data(row).model_dump(mode="json")
        if delete:
            row.deleted_at = utcnow()
        else:
            values = intake_values(db, home.id, body, existing_recipe_id=row.recipe_id)
            for name, value in values.items():
                setattr(row, name, value)
        row.version += 1
        home.recipes_version += 1
        project_legacy_intake(db, home, row)
        after = intake_data(row).model_dump(mode="json")
        audit(db, principal, f"intake:{row.id}", before, None if delete else after, body.reason)
        return {"item": after, "deleted": delete, "recipes_version": home.recipes_version}

    return mutate(
        session_factory,
        principal,
        key,
        f"intake.{'delete' if delete else 'correct'}:{intake_id}",
        body.model_dump(mode="json"),
        apply,
    )


def list_intakes(session_factory, household_id, query):
    scope = cursor_scope(household_id, "intakes", [query.start.isoformat(), query.end.isoformat()])
    after = decode_page(query.cursor, scope)
    with session_factory() as db:
        version = db.scalar(select(Household.recipes_version).where(Household.id == household_id))
        stmt = repository.intakes_query(household_id, query)
        if after:
            stmt = stmt.where(Intake.id > after)
        rows = db.scalars(stmt.order_by(Intake.id).limit(query.limit + 1)).all()
        return IntakePage(
            recipes_version=version,
            items=[intake_data(r) for r in rows[: query.limit]],
            next_cursor=encode_page(rows[query.limit - 1].id, scope)
            if len(rows) > query.limit
            else None,
        )


def intake_summary(session_factory, household_id, query):
    with session_factory() as db:
        version = db.scalar(select(Household.recipes_version).where(Household.id == household_id))
        sums = {name: Decimal(0) for name in NUTRIENTS}
        known = dict.fromkeys(NUTRIENTS, 0)
        count = outside = 0
        # Stream all matching records. Stored nutrition refers to actual portions.
        for row in db.scalars(
            repository.intakes_query(household_id, query).execution_options(yield_per=500)
        ):
            nutrition = Nutrition.model_validate(row.nutrition)
            if nutrition.basis_kind != "actual_portion":
                raise AppError(409, "INVALID_STATE", "摄入记录的营养基准待核对，无法可靠汇总")
            count += 1
            outside += row.origin == "outside"
            for name in NUTRIENTS:
                value = getattr(nutrition, name)
                if value is not None:
                    sums[name] += Decimal(value)
                    known[name] += 1
        return IntakeSummary(
            recipes_version=version,
            start=query.start,
            end=query.end,
            record_count=count,
            outside_count=outside,
            totals={
                name: NutrientTotal(
                    value=format(sums[name], "f") if known[name] else None,
                    unit=UNITS[name],
                    known_records=known[name],
                    unknown_records=count - known[name],
                )
                for name in NUTRIENTS
            },
        )
