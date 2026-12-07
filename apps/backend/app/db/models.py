"""Explicit metadata registry used by Alembic; never calls create_all on startup."""

# Bridge storage is a draft without approved migrations; keep it out of this registry.

from sqlalchemy import MetaData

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
from app.db.base import Base
from app.db.operations import AuditEntry, Operation
from app.devices.models import EdgeDevice, ReceivedEdgeEvent
from app.inventory.models import FoodLot, InventoryAdjustment
from app.jobs.models import Job
from app.media.models import LotPhoto
from app.night_learning.models import (
    MealOccasion,
    NightEvidenceRevision,
    NightLearningBatch,
    NightLearningOperation,
    NightLearningState,
    NightPlanningContext,
)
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
    "MealOccasion",
    "NightEvidenceRevision",
    "NightLearningBatch",
    "NightLearningOperation",
    "NightLearningState",
    "NightPlanningContext",
    "InventoryAdjustment",
    "FoodLot",
    "EdgeDevice",
    "ReceivedEdgeEvent",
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


def migration_metadata() -> MetaData:
    """Return only the tables registered for the business migration graph."""
    metadata = MetaData(naming_convention=Base.metadata.naming_convention)
    registered = {globals()[name].__table__ for name in __all__}
    for table in Base.metadata.sorted_tables:
        if table in registered:
            table.to_metadata(metadata)
    return metadata
