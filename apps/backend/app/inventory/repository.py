from sqlalchemy import select

from app.inventory.models import FoodLot
from app.sessions.models import Household


def read_inventory(db, household_id: str, after: str | None, limit: int, category=None, q=None):
    version = db.scalar(select(Household.inventory_version).where(Household.id == household_id))
    query = select(FoodLot).where(
        FoodLot.household_id == household_id, FoodLot.removed_at.is_(None)
    )
    if category is not None:
        query = query.where(FoodLot.category == category)
    if q is not None:
        query = query.where(FoodLot.name.icontains(q, autoescape=True))
    if after is not None:
        query = query.where(FoodLot.id > after)
    return version, db.scalars(query.order_by(FoodLot.id).limit(limit + 1)).all()
