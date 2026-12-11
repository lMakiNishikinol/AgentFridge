"""⑤ 夜间证据批：把 PostgreSQL 里的真实行为事实交给云端 `night` 入口。

设计边界（见 AGENTS.md 的 ⑤ 说明）：
- 本地调度（A）负责读取增量并调用 `night`；运行时只按明确授权批次取正文。
- 证据正文只来自真实表：已确认/已复核的提案、复核记录、菜谱制作/食用状态与就餐记录。
- 没有的事实不编造：没有评价正文就不生成评价证据。
`night` 侧要求「回执证据 id 集合 == 请求 evidence_refs」，因此这里只返回被点名的证据；
调用方先用 `GET /v1/night/evidence/candidates` 取当前可用 id，再组装 `NightRequest`。
"""

from datetime import UTC, datetime, timedelta, timezone

from fastapi import APIRouter, Request
from pydantic import Field
from sqlalchemy import select

from app.bridge.auth import ServiceToken
from app.bridge.models import BridgeProposal, BridgeProposalReview
from app.chat.models import Conversation, Message
from app.core.errors import AppError
from app.core.protocol import DTO, Envelope, success
from app.recipes.models import Intake, RecipeHistory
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
            # 只有菜谱提案代表「家里做过这道菜」；画像提案不是用餐行为。
            BridgeProposal.kind == "meal",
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
    # 制作/食用状态是有效行为记录：用户把菜谱推进到 prepared/eaten 即视为接受过这道菜。
    recipes = db.scalars(
        select(RecipeHistory)
        .where(
            RecipeHistory.household_id == household_id,
            RecipeHistory.status.in_(("prepared", "eaten")),
            RecipeHistory.updated_at >= start,
            RecipeHistory.updated_at <= end,
        )
        .order_by(RecipeHistory.updated_at.desc())
        .limit(60)
    ).all()
    for row in recipes:
        items.append(
            {
                "evidence_id": row.id,
                "kind": f"recipe_{row.status}",
                "occurred_at": _iso(row.updated_at),
                "version": row.version,
                "state": "active",
                "valid": True,
                "structured_preferences": [],
                "feedback_text": f"{row.name}（{row.status}）"[:500],
            }
        )
    # 就餐记录：只奖励有效记录，删除或纠正过的记录不作为证据。
    intakes = db.scalars(
        select(Intake)
        .where(
            Intake.household_id == household_id,
            Intake.deleted_at.is_(None),
            Intake.consumed_on >= start.date(),
            Intake.consumed_on <= end.date(),
        )
        .order_by(Intake.created_at.desc())
        .limit(60)
    ).all()
    for row in intakes:
        items.append(
            {
                "evidence_id": row.id,
                "kind": "recipe_eaten",
                # 用业务用餐日（含家庭时区）作为发生时间：created_at 是录入时刻，
                # 补录多天记录时会全部落在同一分钟，无法作为跨日行为证据。
                "occurred_at": _iso(
                    datetime(
                        row.consumed_on.year,
                        row.consumed_on.month,
                        row.consumed_on.day,
                        12,
                        tzinfo=timezone(timedelta(hours=8)),
                    )
                ),
                "version": row.version,
                "state": "active",
                "valid": True,
                "structured_preferences": [],
                "feedback_text": f"{row.name} {row.portion}（{row.consumed_on.isoformat()}）".strip()[:500],
            }
        )
    # 用户自己说过的原话（聊天里的 user 回合）：偏好/忌口的唯一原文来源。
    # 只取本家庭未删除会话里的用户消息，助手回复不参与。
    messages = db.scalars(
        select(Message)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(
            Conversation.household_id == household_id,
            Conversation.deleted_at.is_(None),
            Message.role == "user",
            Message.created_at >= start,
            Message.created_at <= end,
        )
        .order_by(Message.created_at.desc())
        .limit(40)
    ).all()
    for row in messages:
        text = (row.content or "").strip()
        if not text:
            continue
        items.append(
            {
                "evidence_id": row.id,
                "kind": "evaluation",
                "occurred_at": _iso(row.created_at),
                "version": 1,
                "state": "active",
                "valid": True,
                "structured_preferences": [],
                "feedback_text": text[:500],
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
