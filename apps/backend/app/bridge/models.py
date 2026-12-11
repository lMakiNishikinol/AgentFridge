from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, UTCDateTime
from app.sessions.models import ID_TYPE


class BridgeContext(Base):
    __tablename__ = "bridge_contexts"
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"), index=True)
    installation_id: Mapped[str] = mapped_column(ID_TYPE)
    task_id: Mapped[str] = mapped_column(ForeignKey("jobs.id"), index=True)
    request_id: Mapped[str] = mapped_column(String(128))
    task_attempt: Mapped[int] = mapped_column(Integer)
    versions: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime())


class GrantBinding(Base):
    __tablename__ = "bridge_grant_bindings"
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    context_id: Mapped[str] = mapped_column(ForeignKey("bridge_contexts.id"), index=True)
    registration: Mapped[dict] = mapped_column(JSON)
    registration_hash: Mapped[str] = mapped_column(ID_TYPE)
    registered: Mapped[bool] = mapped_column(Boolean, default=False)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    revoke_action_id: Mapped[str | None] = mapped_column(ID_TYPE, nullable=True)
    revoke_reason: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    revoke_synced: Mapped[bool] = mapped_column(Boolean, default=False)


class ToolReceipt(Base):
    __tablename__ = "tool_execution_receipts"
    __table_args__ = (
        UniqueConstraint("household_id", "execution_id", name="uq_bridge_receipt_execution"),
    )
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"))
    execution_id: Mapped[str] = mapped_column(ID_TYPE)
    grant_id: Mapped[str] = mapped_column(ForeignKey("bridge_grant_bindings.id"))
    tool: Mapped[str] = mapped_column(String(64))
    payload_hash: Mapped[str] = mapped_column(ID_TYPE)
    result_hash: Mapped[str] = mapped_column(ID_TYPE)
    business_result: Mapped[dict] = mapped_column(JSON)
    completed_at: Mapped[datetime] = mapped_column(UTCDateTime())


class ToolOperation(Base):
    __tablename__ = "bridge_tool_operations"
    __table_args__ = (
        UniqueConstraint("household_id", "tool", "operation_id", name="uq_bridge_tool_operation"),
    )
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"))
    tool: Mapped[str] = mapped_column(String(64))
    operation_id: Mapped[str] = mapped_column(ID_TYPE)
    payload_hash: Mapped[str] = mapped_column(ID_TYPE)
    result_data: Mapped[dict] = mapped_column(JSON)


class BridgeProposal(Base):
    """T02／T03／T04／T05／T07 的提案事实：内容不可变，状态与校验结论另存。

    content_hash 只覆盖 kind/payload/sources/expected_versions，因此状态推进不会改变
    提案内容哈希；payload_hash 由 fridge_bridge.business.proposal_hash 计算，connector
    侧会用同一函数复核，两边不得各自定义哈希口径。
    """

    __tablename__ = "bridge_proposals"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('meal','health','profile_inference')",
            name="kind",
        ),
        CheckConstraint(
            "state IN ('draft','needs_input','reviewed','confirmed','rejected','expired')",
            name="state",
        ),
        CheckConstraint(
            "review_status IN ('not_required','passed','blocked','need_input','failed')",
            name="review_status",
        ),
        CheckConstraint("proposal_version >= 1", name="proposal_version"),
    )
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"), index=True)
    context_id: Mapped[str] = mapped_column(ID_TYPE)
    kind: Mapped[str] = mapped_column(String(32))
    payload: Mapped[dict] = mapped_column(JSON)
    sources: Mapped[list] = mapped_column(JSON)
    expected_versions: Mapped[dict] = mapped_column(JSON)
    payload_hash: Mapped[str] = mapped_column(ID_TYPE)
    proposal_version: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(16))
    eligible_option_ids: Mapped[list | None] = mapped_column(JSON, nullable=True)
    hard_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    review_status: Mapped[str] = mapped_column(String(16))
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime())
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime())


class BridgeProposalReview(Base):
    """T05 复核记录：追加式，保留每次独立复核的结论与问题清单。"""

    __tablename__ = "bridge_proposal_reviews"
    __table_args__ = (
        CheckConstraint(
            "review_status IN ('passed','blocked','need_input','failed')",
            name="review_status",
        ),
        CheckConstraint("expected_proposal_version >= 1", name="proposal_version"),
    )
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"))
    proposal_id: Mapped[str] = mapped_column(ForeignKey("bridge_proposals.id"), index=True)
    context_id: Mapped[str] = mapped_column(ID_TYPE)
    review_status: Mapped[str] = mapped_column(String(16))
    approved_option_ids: Mapped[list | None] = mapped_column(JSON, nullable=True)
    semantic_ok: Mapped[bool] = mapped_column(Boolean)
    issues: Mapped[list] = mapped_column(JSON)
    expected_proposal_version: Mapped[int] = mapped_column(Integer)
    payload_hash: Mapped[str] = mapped_column(ID_TYPE)
    reviewed_at: Mapped[datetime] = mapped_column(UTCDateTime())


class BridgeProfileCommit(Base):
    """T07 写回批次：同一 batch_id 只允许落在一个提案上，用于重放与冲突判定。"""

    __tablename__ = "bridge_profile_commits"
    __table_args__ = (
        UniqueConstraint("household_id", "batch_id", name="uq_bridge_profile_commit_batch"),
        CheckConstraint("outcome IN ('changed','no_change')", name="outcome"),
        CheckConstraint("profile_version >= 0", name="profile_version"),
    )
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"))
    batch_id: Mapped[str] = mapped_column(ID_TYPE)
    proposal_id: Mapped[str] = mapped_column(ForeignKey("bridge_proposals.id"), index=True)
    outcome: Mapped[str] = mapped_column(String(16))
    profile_version: Mapped[int] = mapped_column(Integer)
    committed_at: Mapped[datetime] = mapped_column(UTCDateTime())


class ServiceAudit(Base):
    __tablename__ = "bridge_service_audit"
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    receipt_id: Mapped[str] = mapped_column(ForeignKey("tool_execution_receipts.id"), unique=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id"), index=True)
    actor_kind: Mapped[str] = mapped_column(String(32), default="bridge_service")
    grant_id: Mapped[str] = mapped_column(ForeignKey("bridge_grant_bindings.id"))
    context_id: Mapped[str] = mapped_column(ForeignKey("bridge_contexts.id"))
    tool: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())


class ResultOutbox(Base):
    __tablename__ = "bridge_result_outbox"
    id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    receipt_id: Mapped[str] = mapped_column(ForeignKey("tool_execution_receipts.id"), index=True)
    command_id: Mapped[str] = mapped_column(ID_TYPE)
    encrypted_packet: Mapped[bytes] = mapped_column(LargeBinary(length=2**24 - 1))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    blocked_code: Mapped[str | None] = mapped_column(String(64), nullable=True)


class ConnectorState(Base):
    __tablename__ = "bridge_connector_state"
    installation_id: Mapped[str] = mapped_column(ID_TYPE, primary_key=True)
    consumer_id: Mapped[str] = mapped_column(ID_TYPE)
    pending_claim: Mapped[dict | None] = mapped_column(JSON, nullable=True)
