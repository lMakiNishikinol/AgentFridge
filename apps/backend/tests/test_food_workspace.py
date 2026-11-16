"""New page contracts against real PostgreSQL; no browser preview data or cloud mocks."""

import io
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal

import httpx
import pytest
from PIL import Image
from sqlalchemy import func, select

from app.core.security import utcnow
from app.db.operations import AuditEntry, Operation
from app.inventory.models import FoodLot, InventoryAdjustment
from app.jobs.updates import changed_events
from app.media.models import LotPhoto
from app.nutrition.schemas import business_today
from app.profile.models import HouseholdProfile
from app.recipes.models import Intake, RecipeHistory
from app.sessions.models import Household
from tests.conftest import ORIGIN
from tests.test_http_live import live_server as live_server

pytestmark = pytest.mark.postgres


def headers(session, key="action_01"):
    return {"Origin": ORIGIN, "X-CSRF-Token": session["csrf_token"], "Idempotency-Key": key}


@pytest.fixture
def foods(database, identities):
    with database.begin() as db:
        db.add_all(
            [
                FoodLot(
                    id="lot_a",
                    household_id=identities["first"],
                    name="未登记食品一",
                    category="fresh",
                    quantity=Decimal("3"),
                    unit="份",
                    information_gaps=["name", "nutrition"],
                ),
                FoodLot(
                    id="lot_b",
                    household_id=identities["first"],
                    name="未登记食品一",
                    category="snack",
                    expires_at=utcnow() - timedelta(seconds=1),
                ),
                FoodLot(
                    id="lot_other",
                    household_id=identities["second"],
                    name="其他家庭",
                    category="unknown",
                ),
            ]
        )


@pytest.fixture
def recipes(database, identities):
    with database.begin() as db:
        db.add_all(
            [
                RecipeHistory(
                    id="recipe_a",
                    household_id=identities["first"],
                    name="已接受菜谱",
                    ingredients=["开放食物 200g"],
                    steps=["经确认的步骤"],
                    sources=["fixture-only"],
                ),
                RecipeHistory(
                    id="recipe_b",
                    household_id=identities["first"],
                    name="已制作菜谱",
                    status="prepared",
                ),
                RecipeHistory(
                    id="recipe_other", household_id=identities["second"], name="他人菜谱"
                ),
            ]
        )


def intake_body(**overrides):
    return {
        "recipe_id": None,
        "name": "冰箱外食物",
        "consumed_on": business_today().isoformat(),
        "portion": "半碗",
        "nutrition": {"basis": "actual_portion", "energy": "0.1"},
        **overrides,
    }


def test_inventory_extensions_filter_and_no_shelf_life_guess(logged_in, foods):
    client, _ = logged_in
    data = client.get("/api/v1/inventory?limit=1").json()["data"]
    assert data["items"][0]["expires_at"] is None
    assert data["items"][0]["nutrition"] is None
    assert data["items"][0]["photo_url"] is None
    cursor = data["next_cursor"]
    second = client.get("/api/v1/inventory", params={"cursor": cursor}).json()["data"]
    assert second["items"][0]["lot_id"] == "lot_b"
    assert second["items"][0]["risk_state"] == "expired"
    assert (
        client.get("/api/v1/inventory", params={"cursor": cursor, "category": "fresh"}).status_code
        == 422
    )
    filtered = client.get("/api/v1/inventory?category=snack&q=食品").json()["data"]["items"]
    assert len(filtered) == 1 and filtered[0]["lot_id"] == "lot_b"


def test_lot_correction_replay_conflict_and_ledger(logged_in, foods, database):
    client, session = logged_in
    body = {
        "expected_version": 0,
        "reason": "核对实际份量",
        "name": "明确食品",
        "quantity": "2.5",
        "unit": "份",
        "nutrition": {"energy": "120.00", "basis": "每100g"},
    }
    url = "/api/v1/inventory/lot_a/corrections"
    first = client.post(url, json=body, headers=headers(session))
    assert first.status_code == 200, first.text
    assert (
        client.post(url, json=body, headers=headers(session)).json()["data"] == first.json()["data"]
    )
    assert (
        client.post(url, json={**body, "name": "其他内容"}, headers=headers(session)).status_code
        == 409
    )
    assert (
        client.post(url, json=body, headers=headers(session, "new")).json()["error"]["code"]
        == "VERSION_CONFLICT"
    )
    with database() as db:
        row = db.get(FoodLot, "lot_a")
        assert row.version == 1 and row.quantity == Decimal("2.5")
        assert row.nutrition["source"] == "user_explicit"
        ledger = db.scalar(select(InventoryAdjustment))
        assert ledger.delta == Decimal("-0.5")
        assert db.scalar(select(func.count()).select_from(AuditEntry)) == 1
        assert db.scalar(select(func.count()).select_from(Operation)) == 1


@pytest.mark.parametrize(
    "patch",
    [
        {"quantity": "0"},
        {"quantity": 1.25},
        {"quantity": "1e2"},
        {"quantity": "-1"},
        {"nutrition": {"energy": 12, "basis": "每份"}},
        {"nutrition": {"energy": "NaN", "basis": "每份"}},
        {"name": ""},
        {"name": None},
        {"household_id": "other"},
        {"cooked_on": "2099-01-01"},
    ],
)
def test_correction_invalid_data_has_no_effect(logged_in, foods, database, patch):
    client, session = logged_in
    response = client.post(
        "/api/v1/inventory/lot_a/corrections",
        headers=headers(session),
        json={"expected_version": 0, "reason": "核对", **patch},
    )
    assert response.status_code == 422, response.text
    with database() as db:
        assert db.get(FoodLot, "lot_a").version == 0


def test_correction_dates_and_authorization(logged_in, foods):
    client, session = logged_in
    url = "/api/v1/inventory/lot_a/corrections"
    body = {
        "expected_version": 0,
        "reason": "用户明确日期",
        "cooked_on": business_today().isoformat(),
    }
    assert client.post(url, json=body).status_code == 403
    bad_headers = headers(session)
    bad_headers["X-CSRF-Token"] = "wrong"
    assert client.post(url, json=body, headers=bad_headers).status_code == 403
    assert (
        client.post(
            url, json=body, headers={**headers(session), "Origin": "https://evil.invalid"}
        ).status_code
        == 403
    )
    assert (
        client.post(
            url.replace("lot_a", "lot_other"), json=body, headers=headers(session)
        ).status_code
        == 404
    )
    result = client.post(url, json=body, headers=headers(session)).json()["data"]["item"]
    assert result["cooked_on"] == business_today().isoformat()
    assert result["cooked_at"] is None


def png_bytes():
    stream = io.BytesIO()
    Image.new("RGB", (10, 10), "white").save(stream, format="PNG")
    return stream.getvalue()


def test_photo_evidence_private_and_replay_does_not_duplicate(
    logged_in, foods, database, tmp_path, credentials, monkeypatch
):
    client, session = logged_in
    monkeypatch.setattr(client.app.state.settings, "local_media_dir", tmp_path)
    url = "/api/v1/inventory/lot_a/corrections/photos"
    body = {"expected_version": 0, "reason": "补拍标签"}
    for _ in range(2):
        response = client.post(
            url,
            data={"metadata": json.dumps(body)},
            files=[("files", ("../../unsafe.png", png_bytes(), "image/png"))],
            headers=headers(session),
        )
        assert response.status_code == 200, response.text
    item = response.json()["data"]["item"]
    assert item["name"] == "未登记食品一" and item["nutrition"] is None
    assert item["photo_state"] == "evidence_only"
    photo = client.get(item["photo_url"])
    assert photo.status_code == 200 and photo.content == png_bytes()
    assert photo.headers["cache-control"] == "no-store"
    client.cookies.clear()
    assert client.get(item["photo_url"]).status_code == 401
    login = client.post(
        "/api/v1/session",
        headers={"Origin": ORIGIN},
        json={"account": "bob", "password": credentials[0]},
    )
    assert login.status_code == 201
    assert client.get(item["photo_url"]).status_code == 404
    with database() as db:
        assert db.scalar(select(func.count()).select_from(LotPhoto)) == 1
    assert len(list(tmp_path.iterdir())) == 1


@pytest.mark.parametrize(
    "body,media_type,status",
    [
        (b"not an image", "image/png", 415),
        (b"x" * (5 * 1024 * 1024 + 1), "image/png", 413),
        (b"<svg></svg>", "image/svg+xml", 415),
    ],
    ids=["invalid-image", "over-limit", "svg"],
)
def test_photo_limits(logged_in, foods, body, media_type, status):
    client, session = logged_in
    response = client.post(
        "/api/v1/inventory/lot_a/corrections/photos",
        data={"metadata": '{"expected_version":0,"reason":"补拍"}'},
        files=[("files", ("photo", body, media_type))],
        headers=headers(session),
    )
    assert response.status_code == status, response.text


def test_recipes_real_empty_detail_filter_and_export(logged_in, recipes):
    client, _ = logged_in
    first = client.get("/api/v1/recipes?limit=1").json()["data"]
    assert first["items"][0]["id"] == "recipe_a"
    assert first["next_cursor"]
    assert client.get("/api/v1/recipes/recipe_other").status_code == 404
    assert (
        client.get("/api/v1/recipes?status=prepared").json()["data"]["items"][0]["id"] == "recipe_b"
    )
    export = client.get("/api/v1/recipes/export?limit=1")
    assert export.status_code == 200 and "attachment" in export.headers["content-disposition"]
    assert export.json()["data"]["next_cursor"]
    assert client.get("/api/v1/intakes/summary").json()["data"]["record_count"] == 0


def test_feedback_never_invents_intake_or_preferences(logged_in, recipes, database):
    client, session = logged_in
    body = {"expected_version": 0, "reason": "已制作", "status": "prepared"}
    result = client.post("/api/v1/recipes/recipe_a/feedback", json=body, headers=headers(session))
    assert result.status_code == 200, result.text
    assert result.json()["data"]["item"]["status"] == "prepared"
    with database() as db:
        assert db.scalar(select(func.count()).select_from(Intake)) == 0
        assert db.get(HouseholdProfile, session["household"]["household_id"]) is None


def test_record_intake_exact_totals_all_records_and_unknowns(logged_in, recipes):
    client, session = logged_in
    for number, value in enumerate(["0.1", "0.2", None]):
        body = intake_body(
            nutrition={"energy": value}, recipe_id="recipe_a" if number == 0 else None
        )
        response = client.post(
            "/api/v1/intakes", json=body, headers=headers(session, f"intake_{number}")
        )
        assert response.status_code == 200, response.text
    page = client.get("/api/v1/intakes?limit=1").json()["data"]
    assert len(page["items"]) == 1 and page["next_cursor"]
    summary = client.get("/api/v1/intakes/summary").json()["data"]
    assert summary["record_count"] == 3 and summary["outside_count"] == 2
    assert summary["totals"]["energy"] == {
        "value": "0.3",
        "unit": "kcal",
        "known_records": 2,
        "unknown_records": 1,
    }
    assert summary["totals"]["protein"]["value"] is None
    assert summary["scope"] == "household" and summary["timezone"] == "Asia/Shanghai"


def test_intake_idempotency_correction_deletion_and_zero(logged_in):
    client, session = logged_in
    body = intake_body(nutrition={"energy": "0"})
    response = client.post("/api/v1/intakes", json=body, headers=headers(session))
    created = response.json()["data"]
    assert (
        client.post("/api/v1/intakes", json=body, headers=headers(session)).json()["data"]
        == created
    )
    assert (
        client.post(
            "/api/v1/intakes", json=intake_body(name="变更"), headers=headers(session)
        ).status_code
        == 409
    )
    assert client.get("/api/v1/intakes/summary").json()["data"]["totals"]["energy"]["value"] == "0"
    intake_id = created["item"]["id"]
    correction = {**body, "expected_version": 0, "reason": "核对", "nutrition": {"energy": "20"}}
    assert (
        client.post(
            f"/api/v1/intakes/{intake_id}/corrections",
            json=correction,
            headers=headers(session, "fix"),
        ).status_code
        == 200
    )
    deletion = {"expected_version": 1, "reason": "删除误录"}
    url = f"/api/v1/intakes/{intake_id}/deletion"
    for _ in range(2):
        assert (
            client.post(url, json=deletion, headers=headers(session, "delete")).status_code == 200
        )
    assert client.get("/api/v1/intakes/summary").json()["data"]["record_count"] == 0


@pytest.mark.parametrize(
    "patch",
    [
        {"recipe_id": "recipe_other"},
        {"consumed_on": "2099-01-01"},
        {"portion": ""},
        {"nutrition": {"basis": "每100g", "energy": "20"}},
        {"nutrition": {"energy": 20}},
        {"nutrition": {"energy": "-1"}},
        {"household_id": "someone"},
    ],
)
def test_intake_rejects_untrusted_scope_and_bad_basis(logged_in, recipes, patch):
    client, session = logged_in
    response = client.post("/api/v1/intakes", json=intake_body(**patch), headers=headers(session))
    assert response.status_code == (404 if patch.get("recipe_id") else 422), response.text


def test_recipe_delete_retains_independent_intake_and_audit(logged_in, recipes, database):
    client, session = logged_in
    intake = intake_body(recipe_id="recipe_a")
    recorded = client.post("/api/v1/intakes", json=intake, headers=headers(session))
    assert recorded.status_code == 200
    intake_id = recorded.json()["data"]["item"]["id"]
    url = "/api/v1/recipes/recipe_a/deletion"
    body = {"expected_version": 0, "reason": "删除历史"}
    assert client.post(url, json=body, headers=headers(session, "delete")).status_code == 200
    assert client.get("/api/v1/recipes/recipe_a").status_code == 404
    assert client.get("/api/v1/intakes/summary").json()["data"]["record_count"] == 1
    assert (
        client.post(
            "/api/v1/intakes", json=intake, headers=headers(session, "new-intake")
        ).status_code
        == 404
    )
    correction = {**intake, "expected_version": 0, "reason": "核对份量", "portion": "半碗"}
    path = f"/api/v1/intakes/{intake_id}/corrections"
    foreign = {**correction, "recipe_id": "recipe_other"}
    assert client.post(path, json=foreign, headers=headers(session, "foreign")).status_code == 404
    corrected = client.post(path, json=correction, headers=headers(session, "fix-intake"))
    assert corrected.status_code == 200
    item = corrected.json()["data"]["item"]
    assert (item["recipe_id"], item["origin"], item["portion"], item["version"]) == (
        "recipe_a",
        "recipe",
        "半碗",
        1,
    )
    with database() as db:
        assert db.get(RecipeHistory, "recipe_a").deleted_at is not None
        assert db.scalar(select(func.count()).select_from(AuditEntry)) == 3


def test_profile_default_personalized_and_cross_family(logged_in, database, identities):
    client, _ = logged_in
    initial = client.get("/api/v1/profile").json()["data"]
    assert initial["mode"] == "default" and initial["label"] == "默认，未个性化"
    assert initial["targets"] == [] and initial["default_reference"]["targets"] == []
    assert "一般成年人" in initial["default_reference"]["applicable_to"]
    assert any("均衡" in item["title"] for item in initial["default_reference"]["needs"])
    with database.begin() as db:
        row = HouseholdProfile(
            household_id=identities["first"],
            personalized=False,
            targets=[{"label": "未确认目标", "value": "1800", "unit": "kcal", "source": "fixture"}],
        )
        db.add(row)
    assert client.get("/api/v1/profile").json()["data"]["targets"] == []
    with database.begin() as db:
        row = db.get(HouseholdProfile, identities["first"])
        row.personalized = True
        row.targets = [
            {"label": "已确认目标", "value": "1800", "unit": "kcal", "source": "fixture"}
        ]
        row.restrictions = ["用户明确限制"]
        row.sources = ["fixture"]
        row.inferred = [
            {
                "title": "推测",
                "description": "有待核对",
                "source": "fixture",
                "evidence_refs": ["fixture_message"],
                "updated_at": utcnow().isoformat(),
            }
        ]
        db.add(HouseholdProfile(household_id=identities["second"], restrictions=["他人隐私"]))
        db.get(Household, identities["first"]).profile_version += 1
    response = client.get("/api/v1/profile")
    data = response.json()["data"]
    assert data["mode"] == "personalized" and data["profile_version"] == 1
    assert data["targets"][0]["value"] == "1800"
    assert data["inferred"][0]["state"] == "pending_confirmation"
    assert "他人隐私" not in response.text


def test_recipes_update_notification_uses_one_stream():
    previous = {"inventory_version": 0, "profile_version": 0, "recipes_version": 0, "tasks": {}}
    events = list(changed_events(previous, {**previous, "recipes_version": 1}))
    assert len(events) == 1 and events[0].event == "recipes.updated"
    assert events[0].data == {"recipes_version": 1}


def test_concurrent_same_key_and_same_version_over_real_http(
    live_server, credentials, foods, database
):
    with httpx.Client(base_url=live_server) as client:
        result = client.post(
            "/api/v1/session",
            headers={"Origin": ORIGIN},
            json={"account": "alice", "password": credentials[0]},
        )
        session = result.json()["data"]
        cookie = client.cookies.get("agentfridge_session")

    def post(key, name):
        with httpx.Client(base_url=live_server, cookies={"agentfridge_session": cookie}) as client:
            return client.post(
                "/api/v1/inventory/lot_a/corrections",
                headers=headers(session, key),
                json={"expected_version": 0, "reason": "并发核对", "name": name},
            )

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: post("same_key", "同一内容"), range(2)))
    assert [r.status_code for r in results] == [200, 200]
    assert results[0].json()["data"] == results[1].json()["data"]
    with database() as db:
        assert db.get(FoodLot, "lot_a").version == 1
        assert db.scalar(select(func.count()).select_from(AuditEntry)) == 1


def test_omitted_and_explicit_null_corrections_are_different_actions(logged_in, foods):
    client, session = logged_in
    body = {"expected_version": 0, "reason": "核对", "name": "新名称"}
    url = "/api/v1/inventory/lot_a/corrections"
    assert client.post(url, json=body, headers=headers(session)).status_code == 200
    response = client.post(url, json={**body, "nutrition": None}, headers=headers(session))
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"


def test_clearing_facts_keeps_unknown_gaps(logged_in, foods):
    client, session = logged_in
    body = {
        "expected_version": 0,
        "reason": "原份量无法确认",
        "quantity": None,
        "nutrition": None,
        "cooked_on": None,
    }
    response = client.post(
        "/api/v1/inventory/lot_a/corrections", json=body, headers=headers(session)
    )
    assert response.status_code == 200, response.text
    item = response.json()["data"]["item"]
    assert item["quantity"] is None and item["nutrition"] is None
    assert {"quantity", "nutrition", "cooked_at"} <= set(item["information_gaps"])


def test_recipe_correction_and_stale_version(logged_in, recipes):
    client, session = logged_in
    url = "/api/v1/recipes/recipe_a/corrections"
    body = {
        "expected_version": 0,
        "reason": "修正标题",
        "name": "用户修改标题",
        "description": "纠错说明",
    }
    response = client.post(url, json=body, headers=headers(session))
    assert response.status_code == 200, response.text
    assert client.get("/api/v1/recipes/recipe_a").json()["data"]["name"] == "用户修改标题"
    assert client.post(url, json=body, headers=headers(session, "stale")).status_code == 409


def test_actual_portion_long_text_and_invalid_stored_basis(logged_in, database):
    client, session = logged_in
    response = client.post(
        "/api/v1/intakes", json=intake_body(portion="量" * 80), headers=headers(session)
    )
    assert response.status_code == 200, response.text
    intake_id = response.json()["data"]["item"]["id"]
    with database.begin() as db:
        row = db.get(Intake, intake_id)
        row.nutrition = {**row.nutrition, "basis_kind": "per_100g"}
    response = client.get("/api/v1/intakes/summary")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "INVALID_STATE"


def test_expiry_boundary_and_explicit_long_storage_rule(logged_in, foods, database, monkeypatch):
    from app.inventory.service import lot_data

    client, _ = logged_in
    now = utcnow()
    monkeypatch.setattr("app.inventory.service.utcnow", lambda: now)
    settings = client.app.state.settings
    monkeypatch.setattr(settings, "long_storage_days", {"fresh": 3})
    with database() as db:
        row = db.get(FoodLot, "lot_a")
        row.stored_at = now - timedelta(days=3)
        row.expires_at = now + timedelta(hours=24)
        row.risk_state = "cold_chain_warning"
        item = lot_data(row, [], settings)
        assert item.expiry_state == "expiring" and item.long_stored
        assert item.long_storage_days == 3 and item.risk_state == "cold_chain_warning"
        row.expires_at = now
        assert lot_data(row, [], settings).expiry_state == "expired"
        row.expires_at = None
        row.category = "unknown"
        item = lot_data(row, [], settings)
        assert item.expiry_state == "unknown" and item.long_storage_state == "unknown"
