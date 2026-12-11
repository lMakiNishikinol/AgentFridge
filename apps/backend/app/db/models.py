"""Explicit metadata registry used by Alembic; never calls create_all on startup."""

# 桥接下行通道已建表的四张表由 revision 20261209_pg_0006 承载；授权注册、回执与 outbox
# （bridge_contexts／bridge_grant_bindings／tool_execution_receipts 等）仍是未批准草案，
# 继续留在本注册表之外，避免 Alembic 与真实库结构漂移。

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
from app.bridge.models import (
    BridgeProfileCommit,
    BridgeProposal,
    BridgeProposalReview,
    ToolOperation,
)
from app.chat.models import ChatFolder, ChatRound, Conversation, Message
from app.db.base import Base
from app.db.operations import AuditEntry, Operation
from app.devices.models import EdgeDevice, ReceivedEdgeEvent, ReceivedEdgeFrame
from app.experiments.models import (
    RecipeExperiment,
    RecipeExperimentRating,
    RecipeExperimentTrial,
)
from app.inventory.models import FoodLot, InventoryAdjustment
from app.jobs.models import Job, JobInvocation
from app.media.models import EdgeEventMedia, LotPhoto
from app.model_settings.models import ModelSettings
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
    "ChatFolder",
    "Conversation",
    "Message",
    "MealOccasion",
    "NightEvidenceRevision",
    "NightLearningBatch",
    "NightLearningOperation",
    "NightLearningState",
    "NightPlanningContext",
    "ChatRound",
    "InventoryAdjustment",
    "FoodLot",
    "EdgeDevice",
    "ReceivedEdgeEvent",
    "ReceivedEdgeFrame",
    "EdgeEventMedia",
    "Household",
    "Job",
    "JobInvocation",
    "LoginBucket",
    "User",
    "UserSession",
    "AuditEntry",
    "Operation",
    "LotPhoto",
    "ModelSettings",
    "HouseholdProfile",
    "Intake",
    "RecipeExperiment",
    "RecipeExperimentRating",
    "RecipeExperimentTrial",
    "RecipeHistory",
    "ToolOperation",
    "BridgeProposal",
    "BridgeProposalReview",
    "BridgeProfileCommit",
]


def migration_metadata() -> MetaData:
    """Return only the tables registered for the business migration graph."""
    metadata = MetaData(naming_convention=Base.metadata.naming_convention)
    registered = {globals()[name].__table__ for name in __all__}
    for table in Base.metadata.sorted_tables:
        if table in registered:
            table.to_metadata(metadata)
    return metadata
