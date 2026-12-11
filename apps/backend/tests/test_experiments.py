"""探索配方实验区：候选版本、真实试做、评分绑定与幂等转历史。

真库用例，fixture 口径与 ``tests/test_user_proposals.py`` 相同。
"""

from datetime import UTC, datetime, timedelta

import pytest
from fridge_bridge.business import ProposalCreate, proposal_hash
from sqlalchemy import func, select

from app.bridge.models import BridgeProposal, BridgeProposalReview
from app.core.security import utcnow
from app.experiments.models import (
    RecipeExperiment,
    RecipeExperimentRating,
    RecipeExperimentTrial,
)
from app.recipes.models import RecipeHistory
from tests.conftest import ORIGIN
from tests.test_food_workspace import headers

pytestmark = pytest.mark.postgres

MADE_AT = datetime(2026, 12, 11, 18, 30, tzinfo=UTC)


def meal_payload(*titles):
    options = [
        {
            "option_id": f"option-{index}",
            "mode": "new",
            "title": title,
            "ingredients": [{"name": "番茄", "quantity": "1", "unit": "个"}],
            "steps": ["清洗后按菜谱制作"],
        }
        for index, title in enumerate(titles, start=1)
    ]
    return {"options": options, "recommended_option_id": options[0]["option_id"]}


def save_proposal(
    database,
    household_id,
    result_ref,
    *,
    kind="meal",
    review_status="passed",
    titles=("番茄小菜",),
):
    """实验只读提案状态与 payload，所以只需落一条真实形态的提案。"""
    payload = (
        meal_payload(*titles)
        if kind == "meal"
        else {
            "changes": {"preferences": ["清淡"], "excluded_foods": ["花生"]},
            "source_text": "我确认偏好清淡，排除花生",
        }
    )
    versions = {"profile_version": 0, **({"inventory_version": 0} if kind == "meal" else {})}
    draft = ProposalCreate(kind=kind, payload=payload, sources=[], expected_versions=versions)
    digest = proposal_hash(draft)
    now = utcnow()
    with database.begin() as db:
        db.add(
            BridgeProposal(
                id=result_ref,
                household_id=household_id,
                context_id="experiment-context",
                kind=kind,
                payload=draft.payload.model_dump(mode="json"),
                sources=[],
                expected_versions=versions,
                payload_hash=digest,
                proposal_version=1,
                state="reviewed",
                hard_ok=True,
                review_status=review_status,
                expires_at=now + timedelta(hours=1),
                created_at=now,
                updated_at=now,
            )
        )
        db.flush()
        if review_status == "passed":
            db.add(
                BridgeProposalReview(
                    id=f"review-{result_ref}",
                    household_id=household_id,
                    proposal_id=result_ref,
                    context_id="review-context",
                    review_status="passed",
                    semantic_ok=True,
                    issues=[],
                    expected_proposal_version=1,
                    payload_hash=digest,
                    reviewed_at=now,
                )
            )
    return result_ref


def create_experiment(client, session, key, result_ref, option_id=None):
    body = {"result_ref": result_ref}
    if option_id is not None:
        body["option_id"] = option_id
    return client.post("/api/v1/experiments", json=body, headers=headers(session, key))


def trial(client, session, experiment_ref, key, *, changes=None, note=None):
    body = {"made_at": MADE_AT.isoformat()}
    if changes is not None:
        body["changes"] = changes
    if note is not None:
        body["note"] = note
    return client.post(
        f"/api/v1/experiments/{experiment_ref}/trials", json=body, headers=headers(session, key)
    )


def rate(client, session, experiment_ref, key, *, score=4, tasty=None, comment=None):
    body = {"score": score, "tasty": tasty, "comment": comment}
    return client.post(
        f"/api/v1/experiments/{experiment_ref}/ratings", json=body, headers=headers(session, key)
    )


def promote(client, session, experiment_ref, key):
    return client.post(
        f"/api/v1/experiments/{experiment_ref}/promote", headers=headers(session, key)
    )


def test_create_from_reviewed_meal_proposal_is_idempotent_by_source_option(
    logged_in, database, identities
):
    client, session = logged_in
    save_proposal(database, identities["first"], "meal-proposal")
    first = create_experiment(client, session, "create-a", "meal-proposal")
    assert first.status_code == 200, first.text
    data = first.json()["data"]
    assert data["state"] == "saved" and data["version"] == 1
    assert data["title"] == "番茄小菜" and data["result_ref"] == "meal-proposal"
    assert data["trial_count"] == 0 and data["latest_rating"] is None
    assert data["payload"]["option_id"] == "option-1"
    assert data["payload"]["proposal_version"] == 1
    # 换一个幂等键重放：result_ref+option_id 是稳定身份，仍然是同一个实验。
    replay = create_experiment(client, session, "create-b", "meal-proposal")
    assert replay.status_code == 200, replay.text
    assert replay.json()["data"]["experiment_ref"] == data["experiment_ref"]
    with database() as db:
        assert db.scalar(select(func.count()).select_from(RecipeExperiment)) == 1


def test_create_rejects_unreviewed_non_meal_and_unknown_sources(logged_in, database, identities):
    client, session = logged_in
    save_proposal(database, identities["first"], "meal-blocked", review_status="blocked")
    save_proposal(database, identities["first"], "health-proposal", kind="health")
    save_proposal(database, identities["first"], "meal-two", titles=("番茄小菜", "番茄汤"))
    blocked = create_experiment(client, session, "k1", "meal-blocked")
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "REVIEW_REQUIRED"
    health = create_experiment(client, session, "k2", "health-proposal")
    assert health.status_code == 409
    assert health.json()["error"]["code"] == "EXPERIMENT_SOURCE_INVALID"
    assert create_experiment(client, session, "k3", "no-such-proposal").status_code == 404
    missing_option = create_experiment(client, session, "k4", "meal-two", option_id="option-9")
    assert missing_option.status_code == 404
    second_option = create_experiment(client, session, "k5", "meal-two", option_id="option-2")
    assert second_option.status_code == 200, second_option.text
    assert second_option.json()["data"]["title"] == "番茄汤"


def test_list_is_household_scoped_and_paginates_newest_first(logged_in, database, identities):
    client, session = logged_in
    for result_ref in ("meal-a", "meal-b", "meal-c"):
        save_proposal(database, identities["first"], result_ref)
        created = create_experiment(client, session, f"create-{result_ref}", result_ref)
        assert created.status_code == 200, created.text
    save_proposal(database, identities["second"], "meal-other")
    page = client.get("/api/v1/experiments", params={"limit": 2}).json()["data"]
    assert page["total"] == 3 and len(page["items"]) == 2
    assert [item["result_ref"] for item in page["items"]] == ["meal-c", "meal-b"]
    assert page["items"][0]["state"] == "saved" and page["items"][0]["created_at"]
    rest = client.get("/api/v1/experiments", params={"limit": 2, "offset": 2}).json()["data"]
    assert [item["result_ref"] for item in rest["items"]] == ["meal-a"]
    empty = client.get("/api/v1/experiments", params={"offset": 8}).json()["data"]
    assert empty["items"] == [] and empty["total"] == 3


def test_trial_without_changes_keeps_the_version(logged_in, database, identities):
    client, session = logged_in
    save_proposal(database, identities["first"], "meal-proposal")
    experiment_ref = create_experiment(client, session, "create", "meal-proposal").json()["data"][
        "experiment_ref"
    ]
    response = trial(client, session, experiment_ref, "trial-1", note="第一次试做")
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["state"] == "tried" and data["version"] == 1 and data["trial_count"] == 1
    assert data["trials"][0]["version"] == 1 and data["trials"][0]["changes"] == []
    assert data["trials"][0]["note"] == "第一次试做"
    assert client.get("/api/v1/experiments", params={"state": "tried"}).json()["data"]["total"] == 1
    assert client.get("/api/v1/experiments", params={"state": "saved"}).json()["data"]["total"] == 0


def test_changed_recipe_bumps_version_and_drops_the_previous_rating(
    logged_in, database, identities
):
    client, session = logged_in
    save_proposal(database, identities["first"], "meal-proposal")
    experiment_ref = create_experiment(client, session, "create", "meal-proposal").json()["data"][
        "experiment_ref"
    ]
    assert trial(client, session, experiment_ref, "trial-1").status_code == 200
    rated = rate(client, session, experiment_ref, "rate-1", score=4, tasty=True)
    assert rated.status_code == 200, rated.text
    assert rated.json()["data"]["state"] == "rated"
    revised = trial(
        client,
        session,
        experiment_ref,
        "trial-2",
        changes=[{"field": "steps", "from": ["清洗后按菜谱制作"], "to": ["清洗", "切块"]}],
        note="改刀工",
    )
    assert revised.status_code == 200, revised.text
    data = revised.json()["data"]
    assert data["version"] == 2 and data["state"] == "saved"
    assert data["payload"]["option"]["steps"] == ["清洗", "切块"]
    assert data["trial_count"] == 2
    # 旧评分仍留在历史里，但不再作为当前版本的评分。
    assert data["latest_rating"] is None
    assert [(item["version"], item["score"]) for item in data["ratings"]] == [(1, 4)]
    # 两次试做都是对 v1 做的：带改动的那次记录了改版依据，v2 还没有试做记录。
    assert [item["version"] for item in data["trials"]] == [1, 1]
    with database() as db:
        assert db.scalar(select(func.count()).select_from(RecipeExperimentTrial)) == 2
        assert db.scalar(select(func.count()).select_from(RecipeExperimentRating)) == 1


def test_rating_requires_a_trial_on_the_current_version(logged_in, database, identities):
    client, session = logged_in
    save_proposal(database, identities["first"], "meal-proposal")
    experiment_ref = create_experiment(client, session, "create", "meal-proposal").json()["data"][
        "experiment_ref"
    ]
    fresh = rate(client, session, experiment_ref, "rate-0", score=4)
    assert fresh.status_code == 409
    assert fresh.json()["error"]["code"] == "EXPERIMENT_NOT_TRIED"
    assert trial(client, session, experiment_ref, "trial-1").status_code == 200
    # 改版后新版本没有试做记录，评分同样被拒绝。
    assert (
        trial(
            client,
            session,
            experiment_ref,
            "trial-2",
            changes=[{"field": "steps", "from": ["清洗后按菜谱制作"], "to": ["切块"]}],
        ).status_code
        == 200
    )
    stale = rate(client, session, experiment_ref, "rate-2", score=5)
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "EXPERIMENT_NOT_TRIED"
    with database() as db:
        assert db.scalar(select(func.count()).select_from(RecipeExperimentRating)) == 0


def test_promote_requires_an_explicit_tasty_rating(logged_in, database, identities):
    client, session = logged_in
    save_proposal(database, identities["first"], "meal-proposal")
    experiment_ref = create_experiment(client, session, "create", "meal-proposal").json()["data"][
        "experiment_ref"
    ]
    untried = promote(client, session, experiment_ref, "promote-0")
    assert untried.status_code == 409
    assert untried.json()["error"]["code"] == "EXPERIMENT_NOT_TASTY"
    assert trial(client, session, experiment_ref, "trial-1").status_code == 200
    rated = rate(client, session, experiment_ref, "rate-1", score=3, tasty=False)
    assert rated.status_code == 200, rated.text
    refused = promote(client, session, experiment_ref, "promote-1")
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "EXPERIMENT_NOT_TASTY"
    with database() as db:
        assert db.scalar(select(func.count()).select_from(RecipeHistory)) == 0


def test_promote_writes_recipe_history_once_and_reports_repeats(logged_in, database, identities):
    client, session = logged_in
    save_proposal(database, identities["first"], "meal-proposal")
    experiment_ref = create_experiment(client, session, "create", "meal-proposal").json()["data"][
        "experiment_ref"
    ]
    assert trial(client, session, experiment_ref, "trial-1").status_code == 200
    assert rate(client, session, experiment_ref, "rate-1", score=5, tasty=True).status_code == 200
    first = promote(client, session, experiment_ref, "promote-a")
    assert first.status_code == 200, first.text
    data = first.json()["data"]
    assert data["already_promoted"] is False and data["state"] == "promoted"
    assert data["recipe_id"]
    with database() as db:
        recipes = db.scalars(select(RecipeHistory)).all()
        assert len(recipes) == 1 and recipes[0].id == data["recipe_id"]
        assert recipes[0].result_ref == experiment_ref
        assert recipes[0].name == "番茄小菜" and recipes[0].ingredients == ["番茄 1个"]
        assert recipes[0].proposal_snapshot["experiment_ref"] == experiment_ref
        assert recipes[0].proposal_snapshot["rating"]["tasty"] is True
    # 同一幂等键重放：回执原样返回，不重复插入。
    repeat = promote(client, session, experiment_ref, "promote-a")
    assert repeat.json()["data"] == data
    # 换键再调：不写库，只把 already_promoted 置真。
    again = promote(client, session, experiment_ref, "promote-b")
    assert again.status_code == 200, again.text
    assert again.json()["data"]["already_promoted"] is True
    assert again.json()["data"]["recipe_id"] == data["recipe_id"]
    with database() as db:
        assert db.scalar(select(func.count()).select_from(RecipeHistory)) == 1


def test_experiments_are_household_scoped(logged_in, database, identities, credentials):
    client, session = logged_in
    save_proposal(database, identities["first"], "meal-mine")
    experiment_ref = create_experiment(client, session, "create", "meal-mine").json()["data"][
        "experiment_ref"
    ]
    # 另一个家庭的提案也不能拿来建实验。
    save_proposal(database, identities["second"], "meal-foreign")
    foreign = create_experiment(client, session, "create-foreign", "meal-foreign")
    assert foreign.status_code == 404
    login = client.post(
        "/api/v1/session",
        headers={"Origin": ORIGIN},
        json={"account": "bob", "password": credentials[0]},
    )
    assert login.status_code == 201, login.text
    bob = login.json()["data"]
    assert client.get(f"/api/v1/experiments/{experiment_ref}").status_code == 404
    assert (
        client.post(
            f"/api/v1/experiments/{experiment_ref}/trials",
            json={"made_at": MADE_AT.isoformat()},
            headers=headers(bob, "bob-trial"),
        ).status_code
        == 404
    )
    assert client.get("/api/v1/experiments").json()["data"]["total"] == 0
