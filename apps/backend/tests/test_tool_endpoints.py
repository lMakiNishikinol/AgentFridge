"""本地业务下行通道（T01—T07）与对账端点。

每个响应都再用共享契约（`fridge_bridge`）复核一遍：`validate_business_result` 校验工具
输出形状与 `request_id` 关联，`validate_result_binding` 校验 result_ref／版本／哈希绑定。
这样测试不仅看后端的自洽，还证明 connector 侧能收下同一包络。
"""

import json
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from fridge_bridge.business import (
    ProposalCreate,
    proposal_hash,
    validate_business_result,
    validate_result_binding,
)
from fridge_bridge.contracts import BusinessResult, ToolInput
from sqlalchemy import func, select

from app.application import create_app
from app.bridge.models import BridgeProposalReview, ToolOperation
from app.core.config import Settings
from app.core.security import new_id
from app.inventory.models import FoodLot
from app.profile.models import HouseholdProfile
from app.sessions.models import Household

FIXTURES = (
    Path(__file__).resolve().parents[3] / "packages/bridge-contracts/fixtures/business_v0.2.json"
)
PACKETS = json.loads(FIXTURES.read_text(encoding="utf-8"))
ORIGIN = "http://localhost:5173"
TOKEN = "tool-endpoint-test-service-token-0001"
OTHER_TOKEN = "tool-endpoint-test-service-token-0002"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
INVENTORY_VERSION = 4
PROFILE_VERSION = 2


def _lot_nutrition() -> dict:
    """库存侧真实保存的每 100 克营养记录（用户显式录入）。"""
    return {
        "energy": "116",
        "protein": "2.6",
        "fat": "0.3",
        "carbs": "25.9",
        "sodium": "2",
        "basis": "每100克",
        "source": "user_explicit",
        "basis_kind": "per_100g",
    }


@pytest.fixture
def bridge_home(database):
    """单家庭 + 一条可换算营养的库存；固定版本号与共享契约 fixture 对齐。

    家庭先单独 flush：裸外键列不构成 flush 依赖，同批插入会先写 food_lots。
    """
    with database.begin() as db:
        home = Household(
            id=new_id("home"),
            name="下行通道测试家庭",
            inventory_version=INVENTORY_VERSION,
            profile_version=PROFILE_VERSION,
        )
        db.add(home)
        db.flush()
        db.add(
            FoodLot(
                id="lot_1",
                household_id=home.id,
                name="米饭",
                category="leftover",
                quantity=Decimal("200"),
                unit="g",
                version=1,
                nutrition=_lot_nutrition(),
            )
        )
        db.flush()
        return home.id


@pytest.fixture
def bridge_settings(postgres_settings, bridge_home):
    return Settings(
        _env_file=None,
        env="test",
        database_url=postgres_settings.database_url.get_secret_value(),
        allowed_hosts=["testserver", "127.0.0.1", "localhost"],
        allowed_origins=[ORIGIN],
        connector_household_id=bridge_home,
        connector_business_token=TOKEN,
    )


@pytest.fixture
def bridge_client(bridge_settings):
    with TestClient(create_app(bridge_settings, configure_logs=False)) as client:
        yield client


def call(
    client: TestClient,
    tool: str,
    business: dict,
    *,
    operation_id: str | None = None,
    execution_id: str = "exec_1",
    context_id: str = "context_1",
    request_id: str = "req_1",
    headers: dict | None = None,
):
    body = {
        "execution_id": execution_id,
        "operation_id": operation_id,
        "request_id": request_id,
        "context_id": context_id,
        "tool": tool,
        "business": business,
    }
    response = client.post(
        f"/v1/tools/{tool}", json=body, headers=AUTH if headers is None else headers
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert set(payload) == {"ok", "data", "error"}, payload
    # connector 会用注入的 request_id 构造 BusinessResult 并逐工具复核。
    envelope = {
        "ok": payload["ok"],
        "request_id": request_id,
        "data": payload["data"],
        "error": payload["error"],
    }
    result = validate_business_result(tool, envelope, request_id=request_id)
    assert isinstance(result, BusinessResult)
    validate_result_binding(
        tool,
        ToolInput(execution_id=execution_id, operation_id=operation_id, business=business),
        result,
        context_id=context_id,
    )
    return payload


def lookup(client: TestClient, tool: str, operation_id: str, *, execution_id="exec_1"):
    response = client.get(
        f"/v1/operations/{operation_id}",
        params={"tool": tool, "execution_id": execution_id},
        headers=AUTH,
    )
    assert response.status_code == 200, response.text
    return response.json()


def _meal_proposal() -> dict:
    return deepcopy(PACKETS["tool_inputs"]["fridge_proposal_create"])


def _inference_proposal() -> dict:
    return deepcopy(PACKETS["night_proposal"])


# ---- ① 七个工具的正常路径 ----


def test_context_returns_real_inventory_versions_and_profile(bridge_client, bridge_home, database):
    payload = call(bridge_client, "fridge_context", {})
    data = payload["data"]
    assert payload["ok"] is True and payload["error"] is None
    assert data["context_id"] == "context_1"
    assert data["versions"] == {
        "inventory_version": INVENTORY_VERSION,
        "profile_version": PROFILE_VERSION,
    }
    assert [lot["lot_id"] for lot in data["inventory"]] == ["lot_1"]
    lot = data["inventory"][0]
    assert lot["name"] == "米饭" and lot["category"] == "leftover"
    assert lot["quantity"] == "200" and lot["unit"] == "g"
    # 未个性化画像：显式偏好为空，缺口如实上报。
    assert data["profile"] == {"explicit": None, "inferred": []}
    assert "personalized_profile" in data["missing_fields"]
    assert data["candidates"] == []


def test_meal_proposal_create_get_validate_and_nutrition(bridge_client, database):
    business = _meal_proposal()
    created = call(bridge_client, "fridge_proposal_create", business, operation_id="op_meal_1")
    assert created["ok"] is True
    reference = created["data"]["result_ref"]
    expected_hash = proposal_hash(ProposalCreate.model_validate(business))
    assert created["data"]["payload_hash"] == expected_hash
    assert created["data"]["proposal_version"] == 1
    assert created["data"]["state"] == "draft"

    fetched = call(bridge_client, "fridge_proposal_get", {"result_ref": reference})
    assert fetched["data"]["result_ref"] == reference
    assert fetched["data"]["payload_hash"] == expected_hash
    assert fetched["data"]["state"] == "draft"
    assert fetched["data"]["review_status"] == "not_required"
    assert fetched["data"]["hard_ok"] is None
    assert fetched["data"]["payload"] == business["payload"]

    validated = call(
        bridge_client,
        "fridge_proposal_validate",
        {
            "result_ref": reference,
            "expected_proposal_version": 1,
            "payload_hash": expected_hash,
        },
    )
    assert validated["data"]["hard_ok"] is True
    assert validated["data"]["issues"] == []

    # T06：库存里保存的是每 100 克记录，200 克按 2 倍确定性换算。
    nutrition = call(
        bridge_client,
        "fridge_nutrition_estimate",
        {
            "items": [{"lot_id": "lot_1", "name": "米饭", "quantity": "200", "unit": "g"}],
            "sources": [],
            "basis": {"kind": "per_100g", "quantity": "100", "unit": "g"},
        },
    )
    data = nutrition["data"]
    assert data["nutrients"] == {
        "energy_kcal": "232",
        "protein_g": "5.2",
        "fat_g": "0.6",
        "carbs_g": "51.8",
        "sodium_mg": "4",
    }
    assert data["estimated"] is True
    assert data["missing_fields"] == []
    assert [source["source_ref"] for source in data["sources"]] == ["lot_1"]
    assert data["sources"][0]["kind"] == "database"


def test_nutrition_keeps_unknown_instead_of_guessing(bridge_client, database):
    """没有营养记录（或基准不是每 100 克）时不换算，只报缺口。"""
    with database.begin() as db:
        home = db.scalar(select(Household.id))
        db.add(FoodLot(id="lot_unknown", household_id=home, name="未知食材", category="unknown"))
    payload = call(
        bridge_client,
        "fridge_nutrition_estimate",
        {
            "items": [{"lot_id": "lot_unknown", "name": "未知食材"}],
            "sources": [],
            "basis": {"kind": "actual_portion", "quantity": "1", "unit": "serving"},
        },
    )
    data = payload["data"]
    assert data["nutrients"] == {
        "energy_kcal": None,
        "protein_g": None,
        "fat_g": None,
        "carbs_g": None,
        "sodium_mg": None,
    }
    assert data["sources"] == []
    assert "nutrition_source" in data["missing_fields"]
    assert data["estimated"] is True

    # 只要有一个食材缺营养记录，合计就整体保持未知，不用部分合计冒充全量。
    mixed = call(
        bridge_client,
        "fridge_nutrition_estimate",
        {
            "items": [
                {"lot_id": "lot_1", "name": "米饭", "quantity": "200", "unit": "g"},
                {"lot_id": "lot_unknown", "name": "未知食材"},
            ],
            "sources": [],
            "basis": {"kind": "per_100g", "quantity": "100", "unit": "g"},
        },
    )["data"]
    assert mixed["nutrients"]["energy_kcal"] is None
    assert mixed["sources"] == []
    assert "nutrition.energy" in mixed["missing_fields"]


def test_profile_inference_pipeline_writes_profile_and_versions(
    bridge_client, bridge_home, database
):
    business = _inference_proposal()
    expected_hash = proposal_hash(ProposalCreate.model_validate(business))
    created = call(bridge_client, "fridge_proposal_create", business, operation_id="op_night_1")
    reference = created["data"]["result_ref"]

    validated = call(
        bridge_client,
        "fridge_proposal_validate",
        {
            "result_ref": reference,
            "expected_proposal_version": 1,
            "payload_hash": expected_hash,
        },
    )
    assert validated["data"]["hard_ok"] is True

    reviewed = call(
        bridge_client,
        "fridge_review_record",
        {
            "result_ref": reference,
            "expected_proposal_version": 1,
            "payload_hash": expected_hash,
            "semantic_ok": True,
            "issues": [],
        },
        operation_id="op_review_1",
    )
    assert reviewed["data"]["review_status"] == "passed"
    assert reviewed["data"]["proposal_version"] == 1

    committed = call(
        bridge_client,
        "fridge_profile_commit",
        {
            "result_ref": reference,
            "expected_proposal_version": 1,
            "payload_hash": expected_hash,
            "batch_id": "batch_1",
            "expected_profile_version": PROFILE_VERSION,
        },
        operation_id="op_commit_1",
    )
    assert committed["data"]["outcome"] == "changed"
    assert committed["data"]["profile_version"] == PROFILE_VERSION + 1
    assert committed["data"]["batch_id"] == "batch_1"

    with database() as db:
        home = db.get(Household, bridge_home)
        assert home.profile_version == PROFILE_VERSION + 1
        profile = db.get(HouseholdProfile, bridge_home)
        assert profile.inferred == [
            {"key": "cooking_preference", "value": "蒸煮", "evidence_ids": ["chat_1"]}
        ]
        # 显式偏好与限制不因夜间推测被改写。
        assert profile.explicit_preferences == [] and profile.restrictions == []

    # 写回后 T01 立即读到新版本与新推测。
    context = call(bridge_client, "fridge_context", {})
    assert context["data"]["versions"]["profile_version"] == PROFILE_VERSION + 1
    assert context["data"]["profile"]["inferred"] == [
        {"key": "cooking_preference", "value": "蒸煮", "evidence_ids": ["chat_1"]}
    ]

    # 换一个 operation_id 重放同一批次：批次已落地时直接回放原结论，不再推高版本。
    replay = call(
        bridge_client,
        "fridge_profile_commit",
        {
            "result_ref": reference,
            "expected_proposal_version": 1,
            "payload_hash": expected_hash,
            "batch_id": "batch_1",
            "expected_profile_version": PROFILE_VERSION,
        },
        operation_id="op_commit_2",
    )
    assert replay["data"] == committed["data"]
    with database() as db:
        assert db.get(Household, bridge_home).profile_version == PROFILE_VERSION + 1


# ---- ② 写工具幂等 ----


def test_write_tool_repeats_return_the_same_result(bridge_client, database):
    business = _meal_proposal()
    expected_hash = proposal_hash(ProposalCreate.model_validate(business))
    created = call(bridge_client, "fridge_proposal_create", business, operation_id="op_idem_1")
    reference = created["data"]["result_ref"]
    call(
        bridge_client,
        "fridge_proposal_validate",
        {"result_ref": reference, "expected_proposal_version": 1, "payload_hash": expected_hash},
    )
    review = {
        "result_ref": reference,
        "expected_proposal_version": 1,
        "payload_hash": expected_hash,
        "semantic_ok": True,
        "issues": [],
    }
    first = call(bridge_client, "fridge_review_record", review, operation_id="op_idem_review")
    second = call(bridge_client, "fridge_review_record", review, operation_id="op_idem_review")
    assert (
        first
        == second
        == {
            "ok": True,
            "data": {
                "result_ref": reference,
                "approved_option_ids": ["option_1"],
                "proposal_version": 1,
                "payload_hash": expected_hash,
                "review_status": "passed",
                "issues": [],
            },
            "error": None,
        }
    )
    with database() as db:
        assert db.scalar(select(func.count()).select_from(BridgeProposalReview)) == 1
        assert (
            db.scalar(
                select(func.count())
                .select_from(ToolOperation)
                .where(ToolOperation.operation_id == "op_idem_review")
            )
            == 1
        )


def test_same_operation_id_with_different_content_is_conflict(bridge_client):
    call(bridge_client, "fridge_proposal_create", _meal_proposal(), operation_id="op_conflict")
    changed = _meal_proposal()
    changed["expected_versions"]["inventory_version"] = 1
    response = bridge_client.post(
        "/v1/tools/fridge_proposal_create",
        json={
            "execution_id": "exec_1",
            "operation_id": "op_conflict",
            "request_id": "req_1",
            "context_id": "context_1",
            "tool": "fridge_proposal_create",
            "business": changed,
        },
        headers=AUTH,
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"


# ---- ③ 对账：not_started／committed ----


def test_operation_lookup_distinguishes_not_started_and_committed(bridge_client):
    assert lookup(bridge_client, "fridge_proposal_create", "op_never_ran") == {
        "state": "not_started"
    }
    business = _meal_proposal()
    created = call(bridge_client, "fridge_proposal_create", business, operation_id="op_lookup_1")
    recorded = lookup(bridge_client, "fridge_proposal_create", "op_lookup_1")
    assert recorded["state"] == "committed"
    assert recorded["result"]["ok"] is True
    assert recorded["result"]["data"] == created["data"]
    # 对账结果同样是 connector 能复核的包络。
    result = validate_business_result(
        "fridge_proposal_create",
        {"request_id": "req_1", **recorded["result"]},
        request_id="req_1",
    )
    assert result.ok is True


def test_operation_lookup_rejects_read_tools(bridge_client):
    response = bridge_client.get(
        "/v1/operations/op_1",
        params={"tool": "fridge_context", "execution_id": "exec_1"},
        headers=AUTH,
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


# ---- ④ 版本冲突 ----


def test_profile_version_conflict_is_a_business_error(bridge_client, bridge_home, database):
    business = _inference_proposal()
    expected_hash = proposal_hash(ProposalCreate.model_validate(business))
    created = call(bridge_client, "fridge_proposal_create", business, operation_id="op_vc_1")
    reference = created["data"]["result_ref"]
    call(
        bridge_client,
        "fridge_proposal_validate",
        {"result_ref": reference, "expected_proposal_version": 1, "payload_hash": expected_hash},
    )
    call(
        bridge_client,
        "fridge_review_record",
        {
            "result_ref": reference,
            "expected_proposal_version": 1,
            "payload_hash": expected_hash,
            "semantic_ok": True,
            "issues": [],
        },
        operation_id="op_vc_review",
    )
    # 画像在复核之后被新的确认推进。
    with database.begin() as db:
        db.get(Household, bridge_home).profile_version = PROFILE_VERSION + 1
    conflicted = call(
        bridge_client,
        "fridge_profile_commit",
        {
            "result_ref": reference,
            "expected_proposal_version": 1,
            "payload_hash": expected_hash,
            "batch_id": "batch_vc",
            "expected_profile_version": PROFILE_VERSION,
        },
        operation_id="op_vc_commit",
    )
    assert conflicted["ok"] is False
    assert conflicted["data"] is None
    assert conflicted["error"]["code"] == "PROFILE_VERSION_CONFLICT"
    with database() as db:
        assert db.get(Household, bridge_home).profile_version == PROFILE_VERSION + 1
        assert db.get(HouseholdProfile, bridge_home) is None


def test_inventory_version_conflict_blocks_hard_validation(bridge_client, bridge_home, database):
    business = _meal_proposal()
    expected_hash = proposal_hash(ProposalCreate.model_validate(business))
    created = call(bridge_client, "fridge_proposal_create", business, operation_id="op_iv_1")
    reference = created["data"]["result_ref"]
    with database.begin() as db:
        db.get(Household, bridge_home).inventory_version = INVENTORY_VERSION + 1
    validated = call(
        bridge_client,
        "fridge_proposal_validate",
        {"result_ref": reference, "expected_proposal_version": 1, "payload_hash": expected_hash},
    )
    assert validated["ok"] is True
    assert validated["data"]["hard_ok"] is False
    assert [issue["code"] for issue in validated["data"]["issues"]] == [
        "INVENTORY_VERSION_CONFLICT"
    ]
    # 未通过硬校验的提案不能进入独立复核。
    reviewed = call(
        bridge_client,
        "fridge_review_record",
        {
            "result_ref": reference,
            "expected_proposal_version": 1,
            "payload_hash": expected_hash,
            "semantic_ok": True,
            "issues": [],
        },
        operation_id="op_iv_review",
    )
    assert reviewed["error"]["code"] == "PROPOSAL_NOT_REVIEWABLE"


def test_stale_proposal_binding_is_rejected(bridge_client):
    created = call(
        bridge_client, "fridge_proposal_create", _meal_proposal(), operation_id="op_bind"
    )
    reference = created["data"]["result_ref"]
    payload = call(
        bridge_client,
        "fridge_proposal_validate",
        {
            "result_ref": reference,
            "expected_proposal_version": 2,
            "payload_hash": created["data"]["payload_hash"],
        },
    )
    assert payload["error"]["code"] == "PROPOSAL_CONFLICT"


# ---- ⑤ 鉴权 ----


@pytest.mark.parametrize("header", [None, "", "Bearer wrong-token-value", f"Bearer {OTHER_TOKEN}"])
def test_bad_or_missing_service_token_is_401(bridge_client, header):
    headers = {} if header is None else {"Authorization": header}
    response = bridge_client.post(
        "/v1/tools/fridge_context",
        json={
            "execution_id": "exec_1",
            "operation_id": None,
            "request_id": "req_1",
            "context_id": "context_1",
            "tool": "fridge_context",
            "business": {},
        },
        headers=headers,
    )
    assert response.status_code == 401, response.text
    body = response.json()
    assert body["ok"] is False and body["data"] is None
    assert body["error"]["code"] == "UNAUTHENTICATED"
    assert response.headers["WWW-Authenticate"] == "Bearer"

    state = bridge_client.get(
        "/v1/operations/op_1",
        params={"tool": "fridge_proposal_create", "execution_id": "exec_1"},
        headers=headers,
    )
    assert state.status_code == 401


def test_tool_outside_dispatch_table_is_404(bridge_client):
    response = bridge_client.post(
        "/v1/tools/fridge_shell",
        json={
            "execution_id": "exec_1",
            "operation_id": None,
            "request_id": "req_1",
            "context_id": "context_1",
            "tool": "fridge_shell",
            "business": {},
        },
        headers=AUTH,
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"


def test_write_tool_requires_operation_id_and_read_tool_forbids_it(bridge_client):
    missing = bridge_client.post(
        "/v1/tools/fridge_proposal_create",
        json={
            "execution_id": "exec_1",
            "operation_id": None,
            "request_id": "req_1",
            "context_id": "context_1",
            "tool": "fridge_proposal_create",
            "business": _meal_proposal(),
        },
        headers=AUTH,
    )
    assert missing.status_code == 422
    assert missing.json()["error"]["code"] == "VALIDATION_ERROR"

    extra = bridge_client.post(
        "/v1/tools/fridge_context",
        json={
            "execution_id": "exec_1",
            "operation_id": "op_1",
            "request_id": "req_1",
            "context_id": "context_1",
            "tool": "fridge_context",
            "business": {},
        },
        headers=AUTH,
    )
    assert extra.status_code == 422
