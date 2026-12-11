"""管理动作在真实隔离库中持久化，移除不计摄入。"""

import pytest
from sqlalchemy import func, select

from app.chat.models import Conversation
from app.inventory.models import FoodLot, InventoryAdjustment
from app.recipes.models import Intake
from tests.test_food_workspace import headers

pytestmark = pytest.mark.postgres


def test_folder_archive_trash_restore(logged_in, database, identities):
    client, session = logged_in
    with database.begin() as db:
        db.add(
            Conversation(
                id="manage-thread",
                household_id=identities["first"],
                agent="main",
                route_id="1234abcd",
                title="晚餐",
            )
        )
    created = client.post(
        "/api/v1/chat/folders", json={"name": "晚饭"}, headers=headers(session, "folder-create")
    )
    assert created.status_code == 200, created.text
    folder = created.json()["data"]["id"]
    assert client.get("/api/v1/chat/folders").json()["data"] == [{"id": folder, "name": "晚饭"}]
    path = "/api/v1/chat/conversations/main/1234abcd"

    def action(name, version, **extra):
        response = client.post(
            path + "/management",
            json={"action": name, "expected_version": version, **extra},
            headers=headers(session, f"manage-{name}"),
        )
        assert response.status_code == 200, response.text
        return response.json()["data"]

    assert action("move", 0, folder_id=folder)["folder_id"] == folder
    assert action("archive", 1)["archived"]
    assert client.get("/api/v1/chat/conversations").json()["data"]["items"] == []
    assert len(client.get("/api/v1/chat/conversations?view=archived").json()["data"]["items"]) == 1
    assert action("delete", 2)["deleted_at"]
    assert client.get(path).status_code == 404
    assert len(client.get("/api/v1/chat/conversations?view=trash").json()["data"]["items"]) == 1
    assert action("restore", 3)["deleted_at"] is None
    assert client.get(path).status_code == 200
    removed = client.delete(
        f"/api/v1/chat/folders/{folder}", headers=headers(session, "folder-delete")
    )
    assert removed.status_code == 200, removed.text
    assert client.get(path).json()["data"]["folder_id"] is None
    assert action("unarchive", 5)["archived"] is False
    assert len(client.get("/api/v1/chat/conversations").json()["data"]["items"]) == 1


def test_removed_lot_stays_out_of_inventory_and_does_not_create_intake(
    logged_in, database, identities
):
    client, session = logged_in
    with database.begin() as db:
        db.add(
            FoodLot(
                id="remove-lot",
                household_id=identities["first"],
                name="番茄",
                category="fresh",
                quantity=2,
                unit="个",
            )
        )
    path = "/api/v1/inventory/remove-lot/removal"
    body = {"expected_version": 0, "reason": "丢弃"}
    response = client.post(path, json=body, headers=headers(session, "remove-food"))
    assert response.status_code == 200, response.text
    assert (
        client.post(path, json=body, headers=headers(session, "remove-food")).json()["data"]
        == response.json()["data"]
    )
    assert client.get("/api/v1/inventory").json()["data"]["items"] == []
    with database() as db:
        assert db.get(FoodLot, "remove-lot").removed_at is not None
        assert db.scalar(select(func.count()).select_from(InventoryAdjustment)) == 1
        assert db.scalar(select(func.count()).select_from(Intake)) == 0
    correction = client.post(
        "/api/v1/inventory/remove-lot/corrections",
        json={"expected_version": 1, "reason": "纠正", "name": "番茄"},
        headers=headers(session, "edit-removed"),
    )
    assert correction.status_code == 404
