"""Explicit metadata registry used by Alembic; never calls create_all on startup."""

from app.chat.models import Conversation, Message
from app.bridge.models import (  # noqa: F401 - register bridge metadata
    BridgeContext, GrantBinding, ToolReceipt, ToolOperation, ServiceAudit, ResultOutbox, ConnectorState,
)
from app.db.operations import AuditEntry, Operation
from app.inventory.models import FoodLot, InventoryAdjustment
from app.jobs.models import Job
from app.media.models import LotPhoto
from app.profile.models import HouseholdProfile
from app.recipes.models import Intake, RecipeHistory
from app.sessions.models import Household, LoginBucket, User, UserSession

__all__ = [
    "Conversation",
    "Message",
    "InventoryAdjustment",
    "FoodLot",
    "Household",
    "Job",
    "LoginBucket",
    "User",
    "UserSession",
    "AuditEntry",
    "Operation",
    "LotPhoto",
    "HouseholdProfile",
    "Intake",
    "RecipeHistory",
]
