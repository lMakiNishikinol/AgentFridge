from sqlalchemy import select

from app.recipes.models import Intake, RecipeHistory


def recipe(db, household_id, recipe_id, *, include_deleted=False):
    query = select(RecipeHistory).where(
        RecipeHistory.household_id == household_id, RecipeHistory.id == recipe_id
    )
    if not include_deleted:
        query = query.where(RecipeHistory.deleted_at.is_(None))
    return db.scalar(query)


def intake(db, household_id, intake_id):
    return db.scalar(
        select(Intake).where(
            Intake.household_id == household_id, Intake.id == intake_id, Intake.deleted_at.is_(None)
        )
    )


def recipes_query(household_id, query):
    stmt = select(RecipeHistory).where(
        RecipeHistory.household_id == household_id, RecipeHistory.deleted_at.is_(None)
    )
    if query.q is not None:
        stmt = stmt.where(RecipeHistory.name.icontains(query.q, autoescape=True))
    if query.status is not None:
        stmt = stmt.where(RecipeHistory.status == query.status)
    return stmt


def intakes_query(household_id, query):
    return select(Intake).where(
        Intake.household_id == household_id,
        Intake.deleted_at.is_(None),
        Intake.consumed_on >= query.start,
        Intake.consumed_on <= query.end,
    )
