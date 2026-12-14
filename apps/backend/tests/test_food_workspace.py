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

from app.chat.models import Conversation
from app.core.errors import AppError
from app.core.security import utcnow
from app.db.operations import AuditEntry, Operation
from app.inventory.models import FoodLot, InventoryAdjustment
from app.jobs.models import Job
from app.jobs.updates import changed_events
from app.media.models import LotPhoto
from app.media.service import Photo, persist_photos, read_photo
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


def test_production_media_refuses_local_storage(
    logged_in, foods, database, identities, postgres_settings
):
    """Production must report 503 for local media, matching the documented OBS boundary."""
    with database.begin() as db:
        db.add(
            LotPhoto(
                id="photo_prod",
                household_id=identities["first"],
                lot_id="lot_a",
                media_type="image/png",
                digest="a" * 64,
            )
        )
    production = postgres_settings.model_copy(
        update={
            "env": "production",
            "cookie_secure": True,
            "allowed_origins": ["https://app.example"],
        }
    )
    with pytest.raises(AppError) as reading:
        read_photo(database, production, identities["first"], "photo_prod")
    assert (reading.value.status, reading.value.code) == (503, "UPSTREAM_UNAVAILABLE")
    with database.begin() as db, pytest.raises(AppError) as saving:
        persist_photos(
            db,
            production,
            identities["first"],
            "lot_a",
            [Photo(b"\x89PNG", "image/png", "b" * 64)],
        )
    assert (saving.value.status, saving.value.code) == (503, "UPSTREAM_UNAVAILABLE")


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


def test_intake_window_keeps_the_frontend_ninety_three_day_read_valid(logged_in):
    client, _ = logged_in
    today = business_today()
    allowed = client.get(
        "/api/v1/intakes",
        params={"start": (today - timedelta(days=92)).isoformat(), "end": today.isoformat()},
    )
    assert allowed.status_code == 200, allowed.text
    rejected = client.get(
        "/api/v1/intakes",
        params={"start": (today - timedelta(days=93)).isoformat(), "end": today.isoformat()},
    )
    assert rejected.status_code == 422
    assert rejected.json()["error"]["code"] == "VALIDATION_ERROR"


USER_WRITE_ROUTES = [
    ("post", "/api/v1/inventory/lot_x/corrections"),
    ("post", "/api/v1/inventory/lot_x/corrections/photos"),
    ("post", "/api/v1/recipes/recipe_x/corrections"),
    ("post", "/api/v1/recipes/recipe_x/feedback"),
    ("post", "/api/v1/recipes/recipe_x/deletion"),
    ("post", "/api/v1/intakes"),
    ("post", "/api/v1/intakes/intake_x/corrections"),
    ("post", "/api/v1/intakes/intake_x/deletion"),
    ("post", "/api/v1/chat/conversations/main/1234abcd/pin"),
    ("post", "/api/v1/food-events/edge_x/resolve"),
]


def test_every_user_write_requires_csrf_then_idempotency(logged_in):
    """New writes must not skip the CSRF check or the idempotency contract."""
    client, session = logged_in
    body = {"expected_version": 0, "reason": "检查接口顺序"}
    for method, path in USER_WRITE_ROUTES:
        missing_csrf = client.request(method, path, json=body, headers={"Origin": ORIGIN})
        assert missing_csrf.status_code == 403, (path, missing_csrf.text)
        assert missing_csrf.json()["error"]["code"] == "FORBIDDEN", path
        missing_key = client.request(
            method,
            path,
            json=body,
            headers={"Origin": ORIGIN, "X-CSRF-Token": session["csrf_token"]},
        )
        assert missing_key.status_code == 400, (path, missing_key.text)
        assert missing_key.json()["error"]["code"] == "VALIDATION_ERROR", path
    assert len(USER_WRITE_ROUTES) == 10


@pytest.mark.parametrize(
    "path",
    ["/api/v1/inventory", "/api/v1/recipes", "/api/v1/intakes", "/api/v1/chat/conversations"],
)
def test_list_pages_keep_the_documented_limit_bounds(logged_in, path):
    client, _ = logged_in
    for limit in (0, 101):
        response = client.get(path, params={"limit": limit})
        assert response.status_code == 422, (path, limit, response.text)
    assert client.get(path, params={"limit": 1}).status_code == 200, path


def test_inventory_cursor_is_bound_to_its_filters(logged_in, foods):
    client, _ = logged_in
    page = client.get("/api/v1/inventory", params={"limit": 1}).json()["data"]
    assert page["next_cursor"]
    same = client.get("/api/v1/inventory", params={"limit": 1, "cursor": page["next_cursor"]})
    assert same.status_code == 200, same.text
    changed = client.get(
        "/api/v1/inventory",
        params={"limit": 1, "category": "fresh", "cursor": page["next_cursor"]},
    )
    assert changed.status_code == 422, changed.text
    assert changed.json()["error"]["code"] == "VALIDATION_ERROR"


@pytest.mark.parametrize(
    "key",
    [None, "", "k" * 129, "key with space", "key/slash", "key:ok_.-"],
)
def test_idempotency_key_format_is_validated_before_any_write(logged_in, foods, key):
    """规范要求 1—128 位 ASCII 字母、数字或 `_.:-`；非法头必须 400 且不落写。"""
    client, session = logged_in
    sent = {"Origin": ORIGIN, "X-CSRF-Token": session["csrf_token"]}
    if key is not None:
        sent["Idempotency-Key"] = key

    def lot_version():
        items = client.get("/api/v1/inventory?limit=100").json()["data"]["items"]
        return next(item["version"] for item in items if item["lot_id"] == "lot_a")

    before = lot_version()
    response = client.post(
        "/api/v1/inventory/lot_a/corrections",
        json={"expected_version": 0, "reason": "键格式检查", "storage_note": "保留包装"},
        headers=sent,
    )
    if key == "key:ok_.-":
        assert response.status_code == 200, response.text
        assert lot_version() == before + 1
    else:
        assert response.status_code == 400, (key, response.text)
        assert response.json()["error"]["code"] == "VALIDATION_ERROR"
        assert lot_version() == before


def test_over_long_fields_are_422_instead_of_database_errors(logged_in, foods, recipes):
    """Pydantic limits must stay at or below the column sizes for every writable field."""
    client, session = logged_in
    lot_path = "/api/v1/inventory/lot_a/corrections"
    note = client.post(
        lot_path,
        json={"expected_version": 0, "reason": "边界检查", "storage_note": "字" * 1001},
        headers=headers(session, "len_note"),
    )
    assert note.status_code == 422, note.text
    assert note.json()["error"]["code"] == "VALIDATION_ERROR"
    unit = client.post(
        lot_path,
        json={"expected_version": 0, "reason": "边界检查", "unit": "g" * 33},
        headers=headers(session, "len_unit"),
    )
    assert unit.status_code == 422, unit.text
    portion = client.post(
        "/api/v1/intakes",
        json=intake_body(portion="半" * 81),
        headers=headers(session, "len_portion"),
    )
    assert portion.status_code == 422, portion.text
    name = client.post(
        "/api/v1/intakes",
        json=intake_body(name="食" * 101),
        headers=headers(session, "len_name"),
    )
    assert name.status_code == 422, name.text
    recipe_path = "/api/v1/recipes/recipe_a/corrections"
    recipe_body = {"expected_version": 0, "reason": "边界检查", "name": "菜", "description": "说明"}
    over_name = client.post(
        recipe_path,
        json={**recipe_body, "name": "菜" * 256},
        headers=headers(session, "len_recipe_name"),
    )
    assert over_name.status_code == 422, over_name.text
    over_reason = client.post(
        recipe_path,
        json={**recipe_body, "reason": "由" * 1001},
        headers=headers(session, "len_recipe_reason"),
    )
    assert over_reason.status_code == 422, over_reason.text
    over_description = client.post(
        recipe_path,
        json={**recipe_body, "description": "说" * 2001},
        headers=headers(session, "len_recipe_description"),
    )
    assert over_description.status_code == 422, over_description.text
    # Exactly at the column limits the write is accepted, proving no off-by-one.
    boundary = client.post(
        lot_path,
        json={"expected_version": 0, "reason": "边界检查", "storage_note": "字" * 1000},
        headers=headers(session, "len_ok"),
    )
    assert boundary.status_code == 200, boundary.text
    recipe_boundary = client.post(
        recipe_path,
        json={**recipe_body, "name": "菜" * 255, "description": "说" * 2000},
        headers=headers(session, "len_recipe_ok"),
    )
    assert recipe_boundary.status_code == 200, recipe_boundary.text
    item = recipe_boundary.json()["data"]["item"]
    assert (len(item["name"]), len(item["description"])) == (255, 2000)


def test_other_household_objects_are_invisible(logged_in, foods, recipes, database, identities):
    """Every object route must hide the other family behind 404, never 403 or data."""
    client, session = logged_in
    with database.begin() as db:
        db.add_all(
            [
                Intake(
                    id="intake_other",
                    household_id=identities["second"],
                    recorded_by=identities["bob"],
                    name="他人摄入",
                    consumed_on=business_today(),
                    portion="1 份",
                    origin="outside",
                    nutrition={
                        "energy": None,
                        "protein": None,
                        "fat": None,
                        "carbs": None,
                        "sodium": None,
                        "basis": "本次实际食用：1 份",
                        "source": "user_explicit",
                        "basis_kind": "actual_portion",
                    },
                ),
                Job(
                    id="task_other",
                    household_id=identities["second"],
                    request_id="req_other",
                    kind="chat",
                    dedupe_key="chat:conv_other",
                    state="succeeded",
                ),
                Conversation(
                    id="conv_other",
                    household_id=identities["second"],
                    route_id="abcdef01",
                    agent="main",
                    title="他人会话",
                ),
                LotPhoto(
                    id="photo_other",
                    household_id=identities["second"],
                    lot_id="lot_other",
                    media_type="image/png",
                    digest="a" * 64,
                ),
            ]
        )

    def assert_hidden(response, path):
        assert response.status_code == 404, (path, response.text)
        assert response.json()["error"]["code"] == "NOT_FOUND", path

    assert_hidden(client.get("/api/v1/recipes/recipe_other"), "recipe detail")
    assert_hidden(client.get("/api/v1/media/photo_other"), "media")
    assert_hidden(client.get("/api/v1/tasks/task_other"), "task")
    assert_hidden(client.get("/api/v1/chat/conversations/main/abcdef01"), "conversation")
    assert all(
        item["lot_id"] != "lot_other"
        for item in client.get("/api/v1/inventory?limit=100").json()["data"]["items"]
    )
    today = business_today().isoformat()
    intakes = client.get("/api/v1/intakes", params={"start": today, "end": today}).json()["data"]
    assert all(item["id"] != "intake_other" for item in intakes["items"])
    guarded = [
        (
            "/api/v1/recipes/recipe_other/feedback",
            {"expected_version": 0, "reason": "跨家庭检查", "status": "eaten"},
            "scope_1",
        ),
        (
            "/api/v1/inventory/lot_other/corrections",
            {"expected_version": 0, "reason": "跨家庭检查", "storage_note": "x"},
            "scope_2",
        ),
        (
            "/api/v1/intakes/intake_other/deletion",
            {"expected_version": 0, "reason": "跨家庭检查"},
            "scope_3",
        ),
        (
            "/api/v1/chat/conversations/main/abcdef01/pin",
            {"expected_version": 0, "pinned": True},
            "scope_4",
        ),
    ]
    for path, body, key in guarded:
        assert_hidden(client.post(path, json=body, headers=headers(session, key)), path)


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
                "key": "food_preference",
                "value": "有待核对",
                "evidence_ids": ["fixture_message"],
            }
        ]
        db.add(HouseholdProfile(household_id=identities["second"], restrictions=["他人隐私"]))
        db.get(Household, identities["first"]).profile_version += 1
    response = client.get("/api/v1/profile")
    data = response.json()["data"]
    assert data["mode"] == "personalized" and data["profile_version"] == 1
    assert data["targets"][0]["value"] == "1800"
    assert data["inferred"][0]["title"] == "食物偏好"
    assert data["inferred"][0]["description"] == "有待核对"
    assert data["inferred"][0]["evidence_refs"] == ["fixture_message"]
    assert data["inferred"][0]["updated_at"] is None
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
