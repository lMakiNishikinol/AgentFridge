"""The worker uses one HTTP session and one request per recognition attempt."""

import json

import httpx
import pytest
from langchain_core.prompt_values import StringPromptValue

from fridge_agents.errors import AgentFailure
from fridge_agents.vision.bailian_http import BailianHTTPProvider


def test_client_reuse_does_not_retry_connection_failure(monkeypatch, workspace):
    attempts = []
    def handler(request):
        attempts.append(json.loads(request.content))
        if len(attempts) == 1:
            raise httpx.ConnectTimeout("test-only", request=request)
        return httpx.Response(200, json={
            "object": "chat.completion", "id": "result", "model": "qwen-vl",
            "choices": [{"finish_reason": "stop", "message": {"content": '{"foods":[]}'}}],
        })

    client = httpx.Client(transport=httpx.MockTransport(handler))
    clients = []
    def create_client(**options):
        clients.append(options)
        return client

    monkeypatch.setattr(httpx, "Client", create_client)
    provider = BailianHTTPProvider("test", "https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-vl")
    image = workspace.root / "crop.jpg"
    image.write_bytes(b"image fixture")
    prompt = StringPromptValue(text="single image")
    try:
        with pytest.raises(AgentFailure) as failure:
            provider.describe(image, prompt)
        assert failure.value.detail.code == "BAILIAN_TRANSPORT_FAILED"
        assert provider.diagnostics["transport_error"] == "ConnectTimeout"
        assert len(attempts) == 1
        assert provider.describe(image, prompt).content == '{"foods":[]}'
        assert len(clients) == 1
        assert len(attempts) == 2
        assert all(
            sum(part["type"] == "image_url" for part in call["messages"][0]["content"]) == 1
            for call in attempts
        )
    finally:
        provider.close()
    assert client.is_closed
