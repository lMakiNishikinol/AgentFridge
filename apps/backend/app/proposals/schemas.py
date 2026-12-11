from datetime import datetime
from typing import Literal

from fridge_bridge.business import Issue, Kind, Proposal, ReviewStatus
from pydantic import BaseModel, Field

ProposalState = Literal["draft", "needs_input", "reviewed", "confirmed", "rejected", "expired"]


class ProposalQuery(BaseModel):
    """提案列表的筛选与分页：按 updated_at 倒序，offset 由客户端显式给出。"""

    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0)
    state: ProposalState | None = None
    kind: Kind | None = None


class UserProposalSummary(BaseModel):
    """提案列表项：与单条读接口共用字段口径，但不重复返回体积较大的 payload。"""

    result_ref: str
    kind: Kind
    state: ProposalState
    review_status: ReviewStatus
    title: str | None = None
    created_at: datetime
    updated_at: datetime


class UserProposal(Proposal):
    confirmable: bool = False
    confirmable_option_ids: list[str] = Field(default_factory=list)
    option_issues: list[Issue] = Field(default_factory=list)


class UserProposalRejection(BaseModel):
    """用户拒绝提案的回执：只改变提案状态，不应用任何业务快照。"""

    result_ref: str
    state: Literal["rejected"]
