"""读取业务后端的服务端模型连接。"""
import os
import httpx
from .models import RagError


def runtime_connection(purpose):
    url = os.environ.get("AGENTFRIDGE_MODEL_SETTINGS_URL")
    if not url:
        return None
    try:
        with httpx.Client(timeout=10, follow_redirects=False, trust_env=False) as client:
            response = client.get(url, headers={"Authorization": "Bearer " + os.environ.get("AGENTFRIDGE_MODEL_SETTINGS_TOKEN", "")})
        response.raise_for_status()
        value = response.json()["data"][purpose]
        return value if value.get("base_url") else None
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise RagError("MODEL_SETTINGS_UNAVAILABLE", "无法读取业务后端模型设置", 503) from exc
