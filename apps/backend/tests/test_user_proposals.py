"""用户提案确认：复用公共守卫，真实隔离库中只落所选快照。"""

from datetime import timedelta

import pytest
from fridge_bridge.business import ProposalCreate, proposal_hash
from sqlalchemy import func, select

from app.bridge.models import BridgeProposal, BridgeProposalReview
from app.core.security import utcnow
from app.inventory.models import FoodLot
from app.recipes.models import Intake, RecipeHistory
from app.sessions.models import Household
from tests.test_food_workspace import headers

pytestmark = pytest.mark.postgres


def save_proposal(database, identities, *, kind="meal", reviewed=True):
    now = utcnow()
    payload = (
        {
            "options": [
                {
                    "option_id": "option-one",
                    "mode": "new",
                    "title": "番茄小菜",
                    "ingredients": [
                        {"lot_id": "proposal-lot", "name": "番茄", "quantity": "1", "unit": "个"}
                    ],
                    "steps": ["清洗后按菜谱制作"],
                }
            ],
            "recommended_option_id": "option-one",
        }
        if kind == "meal"
        else {
            "changes": {
                "preferences": ["清淡"],
                "excluded_foods": ["花生"],
                "protein_g_target": "60",
            },
            "source_text": "我确认偏好清淡，排除花生，蛋白质目标60克",
        }
    )
    versions = {"profile_version": 0, **({"inventory_version": 0} if kind == "meal" else {})}
    draft = ProposalCreate(kind=kind, payload=payload, sources=[], expected_versions=versions)
    digest = proposal_hash(draft)
    with database.begin() as db:
        db.add(
            FoodLot(
                id="proposal-lot",
                household_id=identities["first"],
                name="番茄",
                category="fresh",
                quantity=2,
                unit="个",
            )
        )
        db.add(
            BridgeProposal(
                id="user-proposal",
                household_id=identities["first"],
                context_id="test-context",
                kind=kind,
                payload=draft.payload.model_dump(mode="json"),
                sources=[],
                expected_versions=versions,
                payload_hash=digest,
                proposal_version=1,
                state="reviewed",
                hard_ok=True,
                review_status="passed",
                expires_at=now + timedelta(hours=1),
                created_at=now,
                updated_at=now,
            )
        )
        db.flush()
        if reviewed:
            db.add(
                BridgeProposalReview(
                    id="user-review",
                    household_id=identities["first"],
                    proposal_id="user-proposal",
                    context_id="review-context",
                    review_status="passed",
                    semantic_ok=True,
                    issues=[],
                    expected_proposal_version=1,
                    payload_hash=digest,
                    reviewed_at=now,
                )
            )
    return {
        "result_ref": "user-proposal",
        "expected_proposal_version": 1,
        "payload_hash": digest,
        "expected_profile_version": 0,
        "expected_inventory_version": 0 if kind == "meal" else None,
        "selected_option_id": "option-one" if kind == "meal" else None,
    }


def save_listed_proposal(
    database,
    household_id,
    result_ref,
    *,
    kind="health",
    state="reviewed",
    updated_at=None,
    expires_at=None,
):
    """列表用例只需要可读摘要，不建复核记录；payload 仍按契约生成真实哈希。"""
    now = utcnow()
    payload = (
        {
            "options": [
                {
                    "option_id": "option-one",
                    "mode": "new",
                    "title": f"{result_ref} 的方案",
                    "ingredients": [{"name": "番茄", "quantity": "1", "unit": "个"}],
                    "steps": ["清洗后按菜谱制作"],
                }
            ],
            "recommended_option_id": "option-one",
        }
        if kind == "meal"
        else {"changes": {"preferences": ["清淡"]}, "source_text": "偏好清淡"}
    )
    versions = {"profile_version": 0, **({"inventory_version": 0} if kind == "meal" else {})}
    draft = ProposalCreate(kind=kind, payload=payload, sources=[], expected_versions=versions)
    stamp = updated_at or now
    with database.begin() as db:
        db.add(
            BridgeProposal(
                id=result_ref,
                household_id=household_id,
                context_id="list-context",
                kind=kind,
                payload=draft.payload.model_dump(mode="json"),
                sources=[],
                expected_versions=versions,
                payload_hash=proposal_hash(draft),
                proposal_version=1,
                state=state,
                hard_ok=True,
                review_status="passed",
                expires_at=expires_at or now + timedelta(hours=1),
                created_at=stamp,
                updated_at=stamp,
            )
        )
    return result_ref


def test_confirmed_meal_has_one_snapshot_and_no_automatic_intake(logged_in, database, identities):
    client, session = logged_in
    body = save_proposal(database, identities)
    path = "/api/v1/proposals/user-proposal"
    assert client.get(path).status_code == 200
    response = client.post(path + "/confirm", json=body, headers=headers(session, "confirm-option"))
    assert response.status_code == 200, response.text
    assert (
        client.post(
            path + "/confirm", json=body, headers=headers(session, "confirm-option")
        ).json()["data"]
        == response.json()["data"]
    )
    with database() as db:
        recipes = db.scalars(select(RecipeHistory)).all()
        assert len(recipes) == 1 and recipes[0].name == "番茄小菜"
        assert recipes[0].proposal_snapshot["selected_option"]["option_id"] == "option-one"
        assert db.scalar(select(func.count()).select_from(Intake)) == 0
        assert db.get(FoodLot, "proposal-lot").quantity == 2
    assert client.get(path).json()["data"]["state"] == "confirmed"


def test_confirmation_requires_a_persisted_matching_review(logged_in, database, identities):
    client, session = logged_in
    body = save_proposal(database, identities, reviewed=False)
    response = client.post(
        "/api/v1/proposals/user-proposal/confirm", json=body, headers=headers(session)
    )
    assert response.status_code == 409 and response.json()["error"]["code"] == "REVIEW_REQUIRED"


def test_changed_inventory_rejects_old_selection(logged_in, database, identities):
    client, session = logged_in
    body = save_proposal(database, identities)
    with database.begin() as db:
        db.get(Household, identities["first"]).inventory_version += 1
    response = client.post(
        "/api/v1/proposals/user-proposal/confirm", json=body, headers=headers(session)
    )
    assert response.status_code == 409
    with database() as db:
        assert db.scalar(select(func.count()).select_from(RecipeHistory)) == 0


def test_confirm_health_updates_the_real_profile(logged_in, database, identities):
    client, session = logged_in
    body = save_proposal(database, identities, kind="health")
    response = client.post(
        "/api/v1/proposals/user-proposal/confirm", json=body, headers=headers(session)
    )
    assert response.status_code == 200, response.text
    profile = client.get("/api/v1/profile").json()["data"]
    assert profile["mode"] == "personalized" and profile["explicit_preferences"] == ["清淡"]
    assert profile["restrictions"] == ["花生"]
    assert profile["targets"][0]["value"] == "60"


def test_user_can_reject_without_applying_any_business_changes(logged_in, database, identities):
    client, session = logged_in
    body = save_proposal(database, identities)
    response = client.post(
        "/api/v1/proposals/user-proposal/reject", json=body, headers=headers(session)
    )
    assert response.status_code == 200, response.text
    assert client.get("/api/v1/proposals/user-proposal").json()["data"]["state"] == "rejected"
    with database() as db:
        assert db.scalar(select(func.count()).select_from(RecipeHistory)) == 0


def test_mixed_options_only_confirm_the_t04_t05_intersection(
    logged_in, database, identities, postgres_settings
):
    from app.bridge.tools import ToolCall, fridge_proposal_validate, fridge_review_record

    client, session = logged_in
    body = save_proposal(database, identities, reviewed=False)
    with database.begin() as db:
        row = db.get(BridgeProposal, "user-proposal")
        payload = dict(row.payload)
        payload["options"] = [
            *payload["options"],
            {
                "option_id": "option-missing",
                "mode": "new",
                "title": "缺料方案",
                "ingredients": [{"name": "没有的食材", "quantity": "1", "unit": "个"}],
                "steps": ["制作"],
            },
        ]
        draft = ProposalCreate(
            kind="meal", payload=payload, sources=[], expected_versions=row.expected_versions
        )
        row.payload = draft.payload.model_dump(mode="json")
        row.payload_hash = proposal_hash(draft)
        row.hard_ok = None
        row.state = "draft"
        body["payload_hash"] = row.payload_hash
    binding = {
        field: body[field] for field in ("result_ref", "expected_proposal_version", "payload_hash")
    }
    settings = postgres_settings.model_copy(update={"connector_household_id": identities["first"]})
    validation = fridge_proposal_validate(
        database, settings, ToolCall("exec-rule", None, "rule-request", "test-context", binding)
    )
    assert validation.ok and validation.data["hard_ok"]
    assert validation.data["eligible_option_ids"] == ["option-one"]
    assert validation.data["option_issues"]
    review = fridge_review_record(
        database,
        settings,
        ToolCall(
            "exec-review",
            "review-partial",
            "review-request",
            "review-context",
            {**binding, "semantic_ok": True, "issues": [], "approved_option_ids": ["option-one"]},
        ),
    )
    assert review.ok, review
    shown = client.get("/api/v1/proposals/user-proposal").json()["data"]
    assert shown["confirmable_option_ids"] == ["option-one"]
    rejected = client.post(
        "/api/v1/proposals/user-proposal/confirm",
        json={**body, "selected_option_id": "option-missing"},
        headers=headers(session, "wrong-option"),
    )
    assert rejected.status_code == 409
    accepted = client.post(
        "/api/v1/proposals/user-proposal/confirm",
        json=body,
        headers=headers(session, "valid-option"),
    )
    assert accepted.status_code == 200, accepted.text


def test_review_blocked_confirm_is_not_a_user_rejection(logged_in, database, identities):
    client, session = logged_in
    body = save_proposal(database, identities)
    with database.begin() as db:
        row = db.get(BridgeProposal, "user-proposal")
        row.review_status = "blocked"
        row.state = "rejected"
    response = client.post(
        "/api/v1/proposals/user-proposal/confirm",
        json=body,
        headers=headers(session, "blocked-confirm"),
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "PROPOSAL_REVIEW_BLOCKED"


def test_expired_proposal_cannot_be_rejected_as_a_user_decision(logged_in, database, identities):
    client, session = logged_in
    body = save_proposal(database, identities)
    with database.begin() as db:
        db.get(BridgeProposal, "user-proposal").expires_at = utcnow() - timedelta(minutes=1)
    response = client.post(
        "/api/v1/proposals/user-proposal/reject", json=body, headers=headers(session)
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "INVALID_STATE"
    assert client.get("/api/v1/proposals/user-proposal").json()["data"]["state"] == "expired"


def test_list_only_returns_this_household(logged_in, database, identities):
    client, _ = logged_in
    save_listed_proposal(database, identities["first"], "list-mine")
    save_listed_proposal(database, identities["second"], "list-other")
    response = client.get("/api/v1/proposals")
    assert response.status_code == 200, response.text
    items = response.json()["data"]
    assert [item["result_ref"] for item in items] == ["list-mine"]
    assert items[0]["kind"] == "health" and items[0]["state"] == "reviewed"
    assert items[0]["review_status"] == "passed" and items[0]["title"] is None
    assert items[0]["created_at"] and items[0]["updated_at"]


def test_list_paginates_newest_first(logged_in, database, identities):
    client, _ = logged_in
    now = utcnow()
    for index in range(3):
        save_listed_proposal(
            database,
            identities["first"],
            f"list-{index}",
            kind="meal",
            updated_at=now + timedelta(minutes=index),
        )
    first = client.get("/api/v1/proposals", params={"limit": 2}).json()["data"]
    assert [item["result_ref"] for item in first] == ["list-2", "list-1"]
    assert first[0]["title"] == "list-2 的方案"
    second = client.get("/api/v1/proposals", params={"limit": 2, "offset": 2}).json()["data"]
    assert [item["result_ref"] for item in second] == ["list-0"]


def test_list_filters_by_effective_state_and_kind(logged_in, database, identities):
    client, _ = logged_in
    now = utcnow()
    save_listed_proposal(database, identities["first"], "list-live")
    save_listed_proposal(database, identities["first"], "list-meal", kind="meal")
    save_listed_proposal(database, identities["first"], "list-done", state="confirmed")
    save_listed_proposal(
        database, identities["first"], "list-old", expires_at=now - timedelta(minutes=1)
    )
    expired = client.get("/api/v1/proposals", params={"state": "expired"}).json()["data"]
    assert [item["result_ref"] for item in expired] == ["list-old"]
    assert expired[0]["state"] == "expired"
    live = client.get("/api/v1/proposals", params={"state": "reviewed"}).json()["data"]
    assert {item["result_ref"] for item in live} == {"list-meal", "list-live"}
    confirmed = client.get("/api/v1/proposals", params={"state": "confirmed"}).json()["data"]
    assert [item["result_ref"] for item in confirmed] == ["list-done"]
    meals = client.get("/api/v1/proposals", params={"kind": "meal"}).json()["data"]
    assert [item["result_ref"] for item in meals] == ["list-meal"]
