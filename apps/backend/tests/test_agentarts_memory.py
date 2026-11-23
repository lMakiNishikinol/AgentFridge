from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.integration.agentarts_memory import ConversationMemory, _SDKBindings


class FakeTextMessage:
    def __init__(self, **kwargs):
        self.values = kwargs


class FakeSearchFilter:
    def __init__(self, **kwargs):
        self.values = kwargs


class FakeClient:
    def __init__(self, **kwargs):
        self.init = kwargs
        self.added = []

    def add_messages(self, **kwargs):
        self.added.append(kwargs)

    def get_last_k_messages(self, session_id, k, space_id):
        return [session_id, k, space_id]

    def search_memories(self, space_id, filters):
        return SimpleNamespace(results=[space_id, filters.values])


def _bindings(client_type=FakeClient):
    return _SDKBindings(client_type, FakeTextMessage, FakeSearchFilter)


def test_memory_disabled_is_complete_noop():
    def forbidden_loader():
        raise AssertionError("关闭时不得导入或调用 SDK")

    memory = ConversationMemory(enabled=False, sdk_loader=forbidden_loader)

    assert memory.append("session-1", [{"role": "user", "content": "你好"}]) is None
    assert memory.last_k("session-1", 5) == []
    assert memory.search("偏好") == []


def test_memory_enabled_append_forwards_expected_arguments():
    memory = ConversationMemory(
        enabled=True,
        space_id="space-1",
        api_key="secret-key",
        sdk_loader=_bindings,
    )

    memory.append(
        "session-1",
        [
            {"role": "user", "content": "少盐"},
            {"role": "assistant", "content": "已记下"},
        ],
        idempotency_key="turn-1",
    )

    client = memory._client
    assert client.init == {"api_key": "secret-key"}
    call = client.added[0]
    assert call["space_id"] == "space-1"
    assert call["session_id"] == "session-1"
    assert call["idempotency_key"] == "turn-1"
    assert [item.values for item in call["messages"]] == [
        {"role": "user", "content": "少盐"},
        {"role": "assistant", "content": "已记下"},
    ]


def test_memory_client_failure_does_not_interrupt_chat_reply():
    class BrokenClient(FakeClient):
        def add_messages(self, **kwargs):
            raise RuntimeError("synthetic cloud failure")

    memory = ConversationMemory(
        enabled=True,
        space_id="space-1",
        api_key="secret-key",
        sdk_loader=lambda: _bindings(BrokenClient),
    )
    reply = "聊天主流程已经生成的回复"

    memory.append("session-1", [{"role": "assistant", "content": reply}])

    assert reply == "聊天主流程已经生成的回复"


@pytest.mark.parametrize(
    "overrides",
    [
        {"memory_space_id": "", "memory_api_key": "key"},
        {"memory_space_id": "space", "memory_api_key": None},
        {"memory_space_id": "space", "memory_api_key": "   "},
    ],
)
def test_memory_enabled_requires_space_id_and_api_key(overrides):
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            database_url="postgresql+psycopg://u:p@localhost/db",
            memory_enabled=True,
            **overrides,
        )
