"""在云上沙箱里直连 RAG 检索，单独验证连通性/鉴权/响应形状。"""
import json
import os

import httpx

base = os.environ.get("AGENTFRIDGE_RAG_URL", "")
token = os.environ.get("RAG_API_TOKEN", "")
print("RAG_URL", base, "token_len", len(token))
url = base.rstrip("/") + "/v1/recipes/search"
try:
    r = httpx.post(
        url,
        json={"query": "土豆 清淡", "top_k": 3},
        headers={"Authorization": f"Bearer {token}"},
        timeout=30,
    )
    print("STATUS", r.status_code)
    print(r.text[:500])
except Exception as exc:
    print("EXC", type(exc).__name__, str(exc)[:300])
