"""Explicit metadata registry used by Alembic; never calls create_all on startup."""

from app.inventory.models import FoodLot
from app.jobs.models import Job
from app.sessions.models import Household, LoginBucket, User, UserSession

__all__ = ["FoodLot", "Household", "Job", "LoginBucket", "User", "UserSession"]
