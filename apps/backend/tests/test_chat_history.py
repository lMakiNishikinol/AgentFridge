import pytest

from app.chat.models import Conversation, Message
from tests.test_food_workspace import headers

pytestmark = pytest.mark.postgres


@pytest.fixture
def conversations(database, identities):
    with database.begin() as db:
        db.add_all(
            [
                Conversation(
                    id="thread_a",
                    household_id=identities["first"],
                    agent="main",
                    route_id="a3f18c02",
                    title="晚餐规划",
                ),
                Conversation(
                    id="thread_b",
                    household_id=identities["first"],
                    agent="health",
                    route_id="d21b47e9",
                    title="明确健康限制",
                ),
                Conversation(
                    id="thread_other",
                    household_id=identities["second"],
                    agent="main",
                    route_id="a3f18c02",
                    title="其他家庭隐私",
                ),
            ]
        )
        db.flush()
        db.add_all(
            [
                Message(
                    id="msg_z",
                    conversation_id="thread_a",
                    sequence=0,
                    role="user",
                    content="第一条",
                ),
                Message(
                    id="msg_a",
                    conversation_id="thread_a",
                    sequence=1,
                    role="assistant",
                    content="第二条",
                ),
            ]
        )


def test_chat_history_scope_agents_and_message_order(logged_in, conversations):
    client, _ = logged_in
    response = client.get("/api/v1/chat/conversations")
    assert response.status_code == 200
    assert "其他家庭隐私" not in response.text
    assert len(response.json()["data"]["items"]) == 2
    filtered = client.get("/api/v1/chat/conversations?agent=health&q=健康").json()["data"]["items"]
    assert len(filtered) == 1 and filtered[0]["agent"] == "health"
    url = "/api/v1/chat/conversations/main/a3f18c02"
    data = client.get(url, params={"limit": 1}).json()["data"]
    assert data["id"] == "a3f18c02" and data["backend_thread_id"] == "thread_a"
    assert data["messages"][0]["content"] == "第一条" and data["next_cursor"]
    following = client.get(url, params={"cursor": data["next_cursor"]}).json()["data"]
    assert following["messages"][0]["content"] == "第二条"
    assert client.get("/api/v1/chat/conversations/health/a3f18c02").status_code == 404
    assert client.get("/api/v1/chat/conversations/main/not-eight-hex").status_code == 422


def test_pin_explicit_state_version_and_replay(logged_in, conversations):
    client, session = logged_in
    url = "/api/v1/chat/conversations/main/a3f18c02/pin"
    body = {"expected_version": 0, "pinned": True}
    for _ in range(2):
        response = client.post(url, json=body, headers=headers(session))
        assert response.status_code == 200, response.text
        assert response.json()["data"]["pinned"] is True
        assert response.json()["data"]["version"] == 1
    assert client.post(url, json=body, headers=headers(session, "different")).status_code == 409
    assert client.post(url, json={"expected_version": 1, "pinned": False}).status_code == 403
