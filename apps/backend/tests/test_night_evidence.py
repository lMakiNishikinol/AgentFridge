"""⑤ 夜间证据批端点：只返回被点名的真实证据，且与请求批次严格绑定。"""

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from app.application import create_app
from app.bridge.models import BridgeProposal, BridgeProposalReview
from app.core.config import Settings
from app.core.security import new_id
from app.sessions.models import Household

pytestmark = pytest.mark.postgres

TOKEN = "night-evidence-test-service-token-0001"
ORIGIN = "http://testserver"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
URL = "/v1/night/evidence"
CANDIDATES = "/v1/night/evidence/candidates"


@pytest.fixture
def night_home(database):
    with database.begin() as db:
        home = Household(
            id=new_id("home"),
            name="夜间证据测试家庭",
            inventory_version=0,
            profile_version=0,
        )
        db.add(home)
        db.flush()
        return home.id


@pytest.fixture
def night_client(postgres_settings, night_home):
    settings = Settings(
        _env_file=None,
        env="test",
        database_url=postgres_settings.database_url.get_secret_value(),
        allowed_hosts=["testserver", "127.0.0.1", "localhost"],
        allowed_origins=[ORIGIN],
        connector_household_id=night_home,
        connector_business_token=TOKEN,
    )
    with TestClient(create_app(settings, configure_logs=False)) as client:
        yield client


def seed_signal(database, household_id):
    """一条已确认的菜谱提案 + 一条复核记录：都是夜间可用的真实证据。"""
    with database.begin() as db:
        proposal = BridgeProposal(
            id=new_id("prop"),
            household_id=household_id,
            context_id=new_id("ctx"),
            kind="meal",
            payload={"title": "番茄炒蛋"},
            sources=[],
            expected_versions={"inventory_version": 1, "profile_version": 0},
            payload_hash=new_id("hash"),
            proposal_version=1,
            state="confirmed",
            hard_ok=True,
            review_status="passed",
            expires_at=datetime(2099, 1, 1, tzinfo=UTC),
            created_at=datetime(2026, 12, 8, 10, 0, tzinfo=UTC),
            updated_at=datetime(2026, 12, 8, 10, 5, tzinfo=UTC),
        )
        db.add(proposal)
        db.flush()
        review = BridgeProposalReview(
            id=new_id("review"),
            household_id=household_id,
            proposal_id=proposal.id,
            context_id=proposal.context_id,
            review_status="passed",
            semantic_ok=True,
            issues=["口味偏咸"],
            expected_proposal_version=1,
            payload_hash=proposal.payload_hash,
            reviewed_at=datetime(2026, 12, 8, 10, 6, tzinfo=UTC),
        )
        db.add(review)
        db.flush()
        return proposal.id, review.id


def test_candidates_list_real_window_evidence(night_client, database, night_home):
    proposal_id, review_id = seed_signal(database, night_home)

    response = night_client.get(CANDIDATES, headers=AUTH)

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    kinds = {item["evidence_id"]: item["kind"] for item in data["evidence"]}
    assert kinds == {proposal_id: "recipe_accepted", review_id: "evaluation"}


def test_evidence_returns_only_requested_refs(night_client, database, night_home):
    proposal_id, review_id = seed_signal(database, night_home)

    response = night_client.post(
        URL,
        json={
            "batch_id": "batch_1",
            "context_id": "ctx_1",
            "expected_profile_version": 0,
            "evidence_refs": [proposal_id],
        },
        headers=AUTH,
    )

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["batch_id"] == "batch_1"
    assert data["context_id"] == "ctx_1"
    assert [item["evidence_id"] for item in data["evidence"]] == [proposal_id]
    assert data["evidence"][0]["feedback_text"] == "番茄炒蛋"
    assert review_id not in {item["evidence_id"] for item in data["evidence"]}


def test_unknown_evidence_ref_is_rejected(night_client, database, night_home):
    seed_signal(database, night_home)

    response = night_client.post(
        URL,
        json={
            "batch_id": "batch_2",
            "context_id": "ctx_2",
            "expected_profile_version": 0,
            "evidence_refs": ["prop_missing"],
        },
        headers=AUTH,
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "NIGHT_EVIDENCE_SCOPE_MISMATCH"


def test_service_token_is_required(night_client):
    response = night_client.post(
        URL,
        json={
            "batch_id": "batch_3",
            "context_id": "ctx_3",
            "expected_profile_version": 0,
            "evidence_refs": ["prop_1"],
        },
    )

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHENTICATED"
