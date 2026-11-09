from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.application import create_app
from app.core.config import BACKEND_ROOT
from app.core.security import token_digest, utcnow, verify_password
from app.db.transactions import run_transaction
from app.inventory.models import FoodLot
from app.jobs.models import Job
from app.jobs.updates import read_snapshot
from app.sessions.models import Household, LoginBucket, User, UserSession
from app.sessions.repository import increment_bucket
from scripts.seed import seed
from tests.conftest import ORIGIN

pytestmark = pytest.mark.postgres


def login(client, credentials, account="alice"):
    return client.post(
        "/api/v1/session",
        headers={"Origin": ORIGIN},
        json={"account": account, "password": credentials[0]},
    )


def test_real_migration_and_readiness(postgres_client, database):
    response = postgres_client.get("/readyz")
    assert response.status_code == 200
    with database() as db:
        expected_head = ScriptDirectory.from_config(
            Config(str(BACKEND_ROOT / "alembic.ini"))
        ).get_current_head()
        assert db.scalar(text("SELECT version_num FROM alembic_version")) == expected_head
        assert db.scalar(text("SHOW transaction_isolation")) == "repeatable read"
        assert {
            "users",
            "households",
            "user_sessions",
            "login_buckets",
            "food_lots",
            "jobs",
        } <= set(inspect(db.bind).get_table_names())


def test_cookie_hash_and_server_side_session(logged_in, database):
    client, data = logged_in
    token = client.cookies.get("agentfridge_session")
    response = client.get("/api/v1/session")
    assert response.status_code == 200 and response.json()["data"] == data
    with database() as db:
        stored = db.scalar(select(UserSession))
        assert stored.token_digest == token_digest(token)
        assert stored.token_digest != token
        assert stored.expires_at.tzinfo is not None
        user = db.get(User, data["user_id"])
        assert user.password_hash.startswith("$argon2id$")


def test_login_sets_cookie_attributes(postgres_client, credentials):
    response = login(postgres_client, credentials)
    cookie = response.headers["set-cookie"].lower()
    assert response.status_code == 201
    assert "httponly" in cookie and "samesite=lax" in cookie and "path=/api/v1" in cookie
    assert "secure" not in cookie  # local HTTP only; production is tested separately


def test_production_secure_cookie(postgres_settings, identities, credentials):
    settings = postgres_settings.model_copy(
        update={
            "env": "production",
            "cookie_secure": True,
            "allowed_origins": ["https://fridge.example"],
            "allowed_hosts": ["fridge.example"],
        }
    )
    with TestClient(
        create_app(settings, configure_logs=False), base_url="https://fridge.example"
    ) as c:
        response = c.post(
            "/api/v1/session",
            headers={"Origin": "https://fridge.example"},
            json={"account": "alice", "password": credentials[0]},
        )
        assert "Secure" in response.headers["set-cookie"]
        assert c.get("/api/v1/session").status_code == 200
        assert c.get("/docs").status_code == 404


def test_invalid_credentials_are_indistinguishable(postgres_client):
    responses = [
        postgres_client.post(
            "/api/v1/session",
            headers={"Origin": ORIGIN},
            json={"account": account, "password": "wrong-password"},
        )
        for account in ("alice", "missing-account")
    ]
    assert [r.status_code for r in responses] == [401, 401]
    assert responses[0].json()["error"] == responses[1].json()["error"]


def test_logout_checks_origin_csrf_and_revokes_replayed_cookie(logged_in, database):
    client, data = logged_in
    token = client.cookies.get("agentfridge_session")
    assert client.post("/api/v1/session/logout", headers={"Origin": ORIGIN}).status_code == 403
    assert (
        client.post(
            "/api/v1/session/logout",
            headers={"Origin": "https://attacker.test", "X-CSRF-Token": data["csrf_token"]},
        ).status_code
        == 403
    )
    assert client.get("/api/v1/session").status_code == 200
    headers = {"Origin": ORIGIN, "X-CSRF-Token": data["csrf_token"]}
    assert client.post("/api/v1/session/logout", headers=headers).status_code == 200
    assert client.post("/api/v1/session/logout", headers=headers).status_code == 200
    client.cookies.set("agentfridge_session", token, domain="testserver.local", path="/api/v1")
    assert client.get("/api/v1/session").status_code == 401
    with database() as db:
        assert db.scalar(select(UserSession)).revoked_at is not None


def test_new_login_rotates_existing_session(postgres_client, credentials, database):
    assert login(postgres_client, credentials).status_code == 201
    old = postgres_client.cookies.get("agentfridge_session")
    assert login(postgres_client, credentials).status_code == 201
    new = postgres_client.cookies.get("agentfridge_session")
    assert new != old
    with database() as db:
        row = db.scalar(select(UserSession).where(UserSession.token_digest == token_digest(old)))
        assert row.revoked_at is not None


@pytest.mark.parametrize("change", ["expired", "disabled"])
def test_expired_or_disabled_sessions_denied(logged_in, database, change):
    client, data = logged_in
    with database.begin() as db:
        if change == "expired":
            db.scalar(select(UserSession)).expires_at = utcnow() - timedelta(seconds=1)
        else:
            db.get(User, data["user_id"]).active = False
    assert client.get("/api/v1/session").status_code == 401
    assert client.get("/api/v1/inventory").status_code == 401


def test_login_limits_persist_between_api_instances(postgres_settings, identities):
    settings = postgres_settings.model_copy(update={"login_account_limit": 2})
    for _ in range(2):
        with TestClient(create_app(settings, configure_logs=False)) as c:
            response = c.post(
                "/api/v1/session",
                headers={"Origin": ORIGIN},
                json={"account": "alice", "password": "wrong"},
            )
            assert response.status_code == 401
    with TestClient(create_app(settings, configure_logs=False)) as c:
        response = c.post(
            "/api/v1/session",
            headers={"Origin": ORIGIN},
            json={"account": "alice", "password": "wrong"},
        )
        assert response.status_code == 429 and "retry-after" in response.headers


def test_atomic_rate_limit_counter_under_concurrency(database):
    now = utcnow()

    def increment(_):
        return run_transaction(
            database, lambda db: increment_bucket(db, "account", "concurrent", now, 300)
        )

    with ThreadPoolExecutor(max_workers=4) as executor:
        counts = list(executor.map(increment, range(8)))
    assert sorted(counts) == list(range(1, 9))
    with database() as db:
        assert db.scalar(select(LoginBucket.attempts)) == 8


def test_inventory_scope_pagination_decimal_and_null(logged_in, identities, database):
    client, _ = logged_in
    with database.begin() as db:
        db.add_all(
            [
                FoodLot(
                    id="lot_01",
                    household_id=identities["first"],
                    name="开放名称零食",
                    category="snack",
                    quantity=Decimal("12.5000"),
                    unit="g",
                    stored_at=utcnow(),
                ),
                FoodLot(
                    id="lot_02",
                    household_id=identities["first"],
                    name="未知袋",
                    category="unknown",
                    quantity=None,
                    unit=None,
                    information_gaps=["quantity", "identity"],
                ),
                FoodLot(
                    id="lot_03",
                    household_id=identities["second"],
                    name="其他家庭食品",
                    category="fresh",
                    quantity=Decimal("1"),
                    unit="g",
                ),
            ]
        )
    page = client.get("/api/v1/inventory?limit=1").json()["data"]
    assert len(page["items"]) == 1 and page["items"][0]["quantity"] == "12.5000"
    assert page["items"][0]["stored_at"].endswith("Z")
    second = client.get("/api/v1/inventory", params={"cursor": page["next_cursor"], "limit": 1})
    assert second.status_code == 200
    assert second.json()["data"]["items"][0]["name"] == "未知袋"
    assert second.json()["data"]["items"][0]["quantity"] is None
    assert second.json()["data"]["next_cursor"] is None
    assert client.get("/api/v1/inventory?limit=101").status_code == 422
    assert (
        client.get("/api/v1/inventory", params={"household_id": identities["second"]}).status_code
        == 422
    )


def test_inventory_search_remains_case_insensitive_and_escapes_wildcards(
    logged_in, identities, database
):
    client, _ = logged_in
    with database.begin() as db:
        db.add(
            FoodLot(
                id="lot_search",
                household_id=identities["first"],
                name="Apple_snack100%",
                category="snack",
            )
        )
    response = client.get("/api/v1/inventory", params={"q": "apple_"})
    assert response.status_code == 200
    assert [row["lot_id"] for row in response.json()["data"]["items"]] == ["lot_search"]
    assert client.get("/api/v1/inventory", params={"q": "apple%"}).json()["data"]["items"] == []


def test_task_authorization_and_original_request_id(logged_in, identities, database):
    client, _ = logged_in
    with database.begin() as db:
        db.add_all(
            [
                Job(
                    id="job_own",
                    household_id=identities["first"],
                    request_id="req_original",
                    kind="vision",
                    dedupe_key="dedupe_own",
                    state="failed",
                    error={"code": "UPSTREAM_TIMEOUT", "message": "调用超时"},
                ),
                Job(
                    id="job_other",
                    household_id=identities["second"],
                    request_id="req_other",
                    kind="vision",
                    dedupe_key="dedupe_other",
                ),
            ]
        )
    response = client.get("/api/v1/tasks/job_own", headers={"X-Request-Id": "req_query"})
    body = response.json()
    assert body["request_id"] == "req_query" and body["data"]["request_id"] == "req_original"
    assert body["ok"] is True and body["data"]["state"] == "failed" and body["error"] is None
    assert client.get("/api/v1/tasks/job_other").status_code == 404
    assert client.get("/api/v1/tasks/job_missing").status_code == 404


def test_postgres_negative_quantity_rollback(database, identities):
    with pytest.raises(DBAPIError) as error, database.begin() as db:
        db.add(
            FoodLot(
                id="lot_invalid",
                household_id=identities["first"],
                name="负库存",
                category="fresh",
                quantity=Decimal("-1"),
                unit="g",
            )
        )
    assert error.value.orig.sqlstate == "23514"  # PostgreSQL CHECK violation
    with database() as db:
        assert db.get(FoodLot, "lot_invalid") is None


def test_job_dedupe_unique_constraint(database, identities):
    with pytest.raises(IntegrityError), database.begin() as db:
        for task_id in ("job_one", "job_two"):
            db.add(
                Job(
                    id=task_id,
                    household_id=identities["first"],
                    request_id="req_original",
                    kind="vision",
                    dedupe_key="same-operation",
                )
            )
    with database() as db:
        assert db.scalars(select(Job)).all() == []


def test_seed_is_idempotent_and_explicit_reset_revokes_sessions(postgres_settings, database):
    settings = postgres_settings.model_copy(
        update={
            "seed_account": "seed_demo",
            "seed_password": SecretStr("test-password-12"),
        }
    )
    assert seed(settings) == "created"
    assert seed(settings) == "already_exists"
    with database() as db:
        users = db.scalars(select(User)).all()
        assert len(users) == 1 and verify_password("test-password-12", users[0].password_hash)
    with TestClient(create_app(settings, configure_logs=False)) as client:
        response = client.post(
            "/api/v1/session",
            headers={"Origin": ORIGIN},
            json={"account": "seed_demo", "password": "test-password-12"},
        )
        assert response.status_code == 201
        assert client.get("/api/v1/session").status_code == 200
        changed = settings.model_copy(update={"seed_password": SecretStr("changed-password-12")})
        assert seed(changed, reset_password=True) == "password_reset"
        assert client.get("/api/v1/session").status_code == 401


def test_sse_snapshot_uses_database_and_rechecks_revocation(logged_in, database, identities):
    client, _ = logged_in
    token = client.cookies.get("agentfridge_session")
    principal = client.app.state.sessions.authenticate(token)
    first = read_snapshot(database, principal)
    with database.begin() as db:
        db.get(Household, identities["first"]).inventory_version += 1
    assert read_snapshot(database, principal)["inventory_version"] == first["inventory_version"] + 1
    with database.begin() as db:
        db.get(UserSession, principal.session_id).revoked_at = utcnow()
    assert read_snapshot(database, principal) is None


def test_sse_wire_format_and_slot_cleanup(logged_in):
    client, _ = logged_in
    with client.stream("GET", "/api/v1/updates") as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        content = response.read().decode()
    assert "event: inventory.updated\ndata:" in content
    assert '"ok":' not in content
    assert client.app.state.active_streams == 0
