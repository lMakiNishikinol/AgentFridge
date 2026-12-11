"""配置变更在下一次模型调用中读取，服务凭据不暴露给提示词。"""
import httpx
from fridge_agents.deploy.model_connections import remote_chat, remote_connection


def test_remote_reader_uses_service_identity(monkeypatch):
    monkeypatch.setenv("AGENTFRIDGE_MODEL_SETTINGS_URL", "https://backend.example/api/v1/settings/models/runtime")
    monkeypatch.setenv("AGENTFRIDGE_MODEL_SETTINGS_TOKEN", "fixture-service-token")
    def respond(request):
        assert request.headers["Authorization"] == "Bearer fixture-service-token"
        return httpx.Response(200, json={"ok": True, "data": {"chat": {"model": "custom", "base_url": "https://provider.example/v1", "api_key": "fixture-key"}}})
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        assert remote_connection("chat", client=client)["model"] == "custom"


def test_model_selection_is_reloaded_for_each_call(monkeypatch):
    from fridge_agents.deploy import model_connections
    monkeypatch.setenv("AGENTFRIDGE_MODEL_SETTINGS_URL", "https://backend.example/runtime")
    values = iter(["first", "second"])
    monkeypatch.setattr(model_connections, "remote_connection", lambda purpose: {"model": next(values), "base_url": "https://provider.example/v1", "api_key": "fixture"})
    def factory(base_url, api_key, *, model):
        return lambda prompt: model + ":" + prompt
    chat = remote_chat(factory)
    assert chat("hello") == "first:hello"
    assert chat("again") == "second:again"
