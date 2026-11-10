"""Explicit metadata registry used by Alembic; never calls create_all on startup."""

# Bridge storage is a draft without approved migrations; keep it out of this registry.

from app.analysis_data.models import (
    AnalysisAttempt,
    AnalysisAuthority,
    AnalysisCurrentPublication,
    AnalysisDataView,
    AnalysisFactEvidence,
    AnalysisItemConfirmation,
    AnalysisObservation,
    AnalysisOperationReceipt,
    AnalysisResult,
    AnalysisSourceVersion,
)
from app.chat.models import Conversation, Message
from app.db.operations import AuditEntry, Operation
from app.inventory.models import FoodLot, InventoryAdjustment
from app.jobs.models import Job
from app.media.models import LotPhoto
from app.profile.models import HouseholdProfile
from app.recipes.models import Intake, RecipeHistory
from app.sessions.models import Household, LoginBucket, User, UserSession

__all__ = [
    "AnalysisObservation",
    "AnalysisItemConfirmation",
    "AnalysisFactEvidence",
    "AnalysisAttempt",
    "AnalysisAuthority",
    "AnalysisSourceVersion",
    "AnalysisDataView",
    "AnalysisResult",
    "AnalysisCurrentPublication",
    "AnalysisOperationReceipt",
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
