"""⑤ 夜间证据批：把 PostgreSQL 里的真实行为事实交给云端 `night` 入口。

设计边界（见 AGENTS.md 的 ⑤ 说明）：
- 本地调度（A）负责读取增量并调用 `night`；运行时只按明确授权批次取正文。
- 证据正文只来自真实表：已确认/已复核的提案（用户接受过某道菜）与复核记录。
- 没有的事实（制作、食用、评价明细）不编造：这些表尚未建立，对应证据类型不出现。

`night` 侧要求「回执证据 id 集合 == 请求 evidence_refs」，因此这里只返回被点名的证据；
调用方先用 `GET /v1/night/evidence/candidates` 取当前可用 id，再组装 `NightRequest`。
"""

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Request
from pydantic import Field
from sqlalchemy import select

from app.bridge.auth import ServiceToken
from app.bridge.models import BridgeProposal, BridgeProposalReview
from app.core.errors import AppError
from app.core.protocol import DTO, Envelope, success
from app.sessions.models import Household

router = APIRouter(prefix="/v1/night", tags=["night-evidence"])

WINDOW_DAYS = 7
SIGNAL_STATES = ("reviewed", "confirmed")


class EvidenceQuery(DTO):
    batch_id: str = Field(min_length=1, max_length=64)
    context_id: str = Field(min_length=1, max_length=64)
    expected_profile_version: int = Field(ge=0, strict=True)
    evidence_refs: list[str] = Field(min_length=1, max_length=100)
    window_start: datetime | None = None
    window_end: datetime | None = None


def _household(settings, db) -> str:
    configured = settings.connector_household_id
    if configured is not None:
        return configured
    identities = db.scalars(select(Household.id)).all()
    if len(identities) != 1:
        raise AppError(503, "UPSTREAM_UNAVAILABLE", "尚未初始化唯一家庭")
    return identities[0]


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _proposal_text(row: BridgeProposal) -> str:
    payload = row.payload or {}
    if isinstance(payload, dict):
        for key in ("title", "name", "summary", "dish"):
            if isinstance(payload.get(key), str) and payload[key].strip():
                return payload[key].strip()[:500]
        options = payload.get("options")
        if isinstance(options, list) and options:
            titles = [item.get("title") for item in options if isinstance(item, dict)]
            joined = "、".join(title for title in titles if isinstance(title, str))
            if joined:
                return joined[:500]
    return row.kind


def _evidence_items(db, household_id: str, start: datetime, end: datetime) -> list[dict]:
    """窗口内的真实证据：接受过的提案 + 复核记录。"""
    items: list[dict] = []
    proposals = db.scalars(
        select(BridgeProposal)
        .where(
            BridgeProposal.household_id == household_id,
            BridgeProposal.state.in_(SIGNAL_STATES),
            BridgeProposal.updated_at >= start,
            BridgeProposal.updated_at <= end,
        )
        .order_by(BridgeProposal.updated_at.desc())
        .limit(60)
    ).all()
    for row in proposals:
        items.append(
            {
                "evidence_id": row.id,
                "kind": "recipe_accepted",
                "occurred_at": _iso(row.updated_at),
                "version": row.proposal_version,
                "state": "active",
                "valid": True,
                "structured_preferences": [],
                "feedback_text": _proposal_text(row),
            }
        )
    reviews = db.scalars(
        select(BridgeProposalReview)
        .where(
            BridgeProposalReview.household_id == household_id,
            BridgeProposalReview.reviewed_at >= start,
            BridgeProposalReview.reviewed_at <= end,
        )
        .order_by(BridgeProposalReview.reviewed_at.desc())
        .limit(60)
    ).all()
    for row in reviews:
        issues = [str(item) for item in (row.issues or []) if str(item).strip()]
        items.append(
            {
                "evidence_id": row.id,
                "kind": "evaluation",
                "occurred_at": _iso(row.reviewed_at),
                "version": row.expected_proposal_version,
                "state": "active",
                "valid": row.semantic_ok,
                "structured_preferences": [],
                "feedback_text": ("；".join(issues) or "复核通过")[:500],
            }
        )
    return items


def _window(body: EvidenceQuery) -> tuple[datetime, datetime]:
    now = datetime.now(UTC)
    end = body.window_end or now
    start = body.window_start or (end - timedelta(days=WINDOW_DAYS))
    if start >= end:
        raise AppError(422, "VALIDATION_ERROR", "证据窗口起始时间必须早于结束时间")
    if end - start > timedelta(days=31):
        raise AppError(422, "VALIDATION_ERROR", "证据窗口跨度不得超过 31 天")
    return start, end


@router.get("/evidence/candidates", response_model=Envelope[dict])
def candidates(request: Request, _: ServiceToken):
    """当前窗口内可用的证据 id，供本地调度组装 NightRequest.evidence_refs。"""
    with request.app.state.session_factory() as db:
        household_id = _household(request.app.state.settings, db)
        start, end = _window(
            EvidenceQuery(
                batch_id="probe",
                context_id="probe",
                expected_profile_version=0,
                evidence_refs=["probe"],
            )
        )
        items = _evidence_items(db, household_id, start, end)
    return success(
        request.state.request_id,
        {"window_start": _iso(start), "window_end": _iso(end), "evidence": items},
    )


@router.post("/evidence", response_model=Envelope[dict])
def evidence(request: Request, body: EvidenceQuery, _: ServiceToken):
    requested = list(dict.fromkeys(body.evidence_refs))
    start, end = _window(body)
    with request.app.state.session_factory() as db:
        household_id = _household(request.app.state.settings, db)
        items = {
            item["evidence_id"]: item for item in _evidence_items(db, household_id, start, end)
        }
    missing = [ref for ref in requested if ref not in items]
    if missing:
        raise AppError(
            422,
            "NIGHT_EVIDENCE_SCOPE_MISMATCH",
            "请求的证据不在当前批次窗口内",
            details={"missing": missing[:10]},
        )
    return success(
        request.state.request_id,
        {
            "batch_id": body.batch_id,
            "context_id": body.context_id,
            "expected_profile_version": body.expected_profile_version,
            "window_start": _iso(start),
            "window_end": _iso(end),
            "evidence": [items[ref] for ref in requested],
            "invalidated_preferences": [],
        },
    )
