"""菜谱 RAG 和业务工具的可信高代码适配。"""

import json
from collections.abc import Callable
from pathlib import Path
from threading import Lock

import httpx
from fridge_bridge.business import (
    WIRE_OUTPUTS,
    ContextResult,
    ToolCheckpoint,
    prepare_tool_call,
    validate_business_result,
    validate_result_binding,
)
from fridge_bridge.contracts import (
    WRITE_TOOLS,
    BusinessResult,
    ErrorBody,
    ToolInput,
    digest,
)
from pydantic import SecretStr

from fridge_agents.orchestration.checkpoints import FileCheckpointSaver
from fridge_agents.orchestration.meal import MealInput, RecipeSearchData, ScopedRead


class StreamableMCPClient:
    """当前业务工具所需的同步 Streamable HTTP 客户端。"""

    def __init__(
        self,
        endpoint: str,
        token: SecretStr,
        *,
        protocol_version: str,
        client: httpx.Client | None = None,
        timeout=120.0,
    ):
        self.endpoint, self.token, self.protocol_version = (
            endpoint,
            token,
            protocol_version,
        )
        self.client, self.timeout = client, timeout
        self.session_id = None
        self.initialized = False
        self._lock = Lock()

    def _post(self, body):
        headers = {
            "Authorization": f"Bearer {self.token.get_secret_value()}",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": self.protocol_version,
        }
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        if self.client is None:
            with httpx.Client(timeout=self.timeout) as client:
                return client.post(
                    self.endpoint, json=body, headers=headers, timeout=self.timeout
                )
        return self.client.post(
            self.endpoint, json=body, headers=headers, timeout=self.timeout
        )

    @staticmethod
    def _message(response, request_id):
        response.raise_for_status()
        if "text/event-stream" in response.headers.get("content-type", ""):
            messages = []
            data = []
            for line in [*response.text.splitlines(), ""]:
                if line.startswith("data:"):
                    data.append(line[5:].lstrip())
                elif not line and data:
                    messages.append(json.loads("\n".join(data)))
                    data = []
        else:
            messages = [response.json()]
        for message in messages:
            if message.get("id") == request_id:
                if message.get("error") is not None:
                    raise ValueError("MCP_PROTOCOL_ERROR")
                return message["result"]
        raise ValueError("MCP_RESPONSE_MISMATCH")

    def _initialize(self):
        with self._lock:
            if self.initialized:
                return
            response = self._post(
                {
                    "jsonrpc": "2.0",
                    "id": "initialize",
                    "method": "initialize",
                    "params": {
                        "protocolVersion": self.protocol_version,
                        "capabilities": {},
                        "clientInfo": {
                            "name": "agentfridge-agents",
                            "version": "0.1.0",
                        },
                    },
                }
            )
            negotiated = self._message(response, "initialize")
            if negotiated.get("protocolVersion") != self.protocol_version:
                raise ValueError("MCP_PROTOCOL_VERSION_MISMATCH")
            self.session_id = response.headers.get("Mcp-Session-Id")
            self._post(
                {"jsonrpc": "2.0", "method": "notifications/initialized"}
            ).raise_for_status()
            self.initialized = True

    def __call__(self, name: str, call: ToolInput) -> dict:
        self._initialize()
        result = self._message(
            self._post(
                {
                    "jsonrpc": "2.0",
                    "id": call.execution_id,
                    "method": "tools/call",
                    "params": {"name": name, "arguments": call.model_dump(mode="json")},
                }
            ),
            call.execution_id,
        )
        structured = result.get("structuredContent")
        texts = [
            json.loads(item["text"])
            for item in result.get("content", [])
            if item.get("type") == "text"
        ]
        if structured is None:
            if len(texts) != 1:
                raise ValueError("MCP_TOOL_RESULT_INVALID")
            structured = texts[0]
        if any(item != structured for item in texts):
            raise ValueError("MCP_TOOL_RESULT_CONFLICT")
        if result.get("isError") and structured.get("ok") is not False:
            raise ValueError("MCP_TOOL_ERROR_INVALID")
        return structured


class RecipeSearchClient:
    def __init__(
        self,
        endpoint: str,
        token: SecretStr,
        *,
        client: httpx.Client | None = None,
        timeout=30.0,
        min_relevance: float | None = None,
    ):
        self.endpoint = endpoint.rstrip("/")
        self.token = token
        self.client = client
        self.timeout = timeout
        # 规划要的是"候选池"，不是"能直接回答的一条"：闸门默认由 RAG 侧决定，
        # 规划路径用 AGENTFRIDGE_RECIPE_MIN_RELEVANCE=0 关闸，再由规划模型判可行。
        self.min_relevance = min_relevance

    def search(self, value: MealInput, query: str) -> ScopedRead[RecipeSearchData]:
        from fridge_agents.planning.meal import MealPlanner

        dishes = MealPlanner.conditions(value).dishes
        dish_query = " ".join(dishes)
        payload = {"query": dish_query or query, "top_k": 5}
        if self.min_relevance is not None:
            payload["min_relevance"] = self.min_relevance
        conditions = value.conditions
        # 只转发形状确定的结构化筛选：口味必须是有标签的列表，'清淡' 这类自然语言
        # 已经写进检索文本，直接当 preference 传会让 RAG 返回 422。
        if isinstance(conditions.get("cuisine"), str):
            payload["cuisine"] = conditions["cuisine"]
        taste = conditions.get("preference")
        if isinstance(taste, list) and taste and all(isinstance(item, str) for item in taste):
            payload["preference"] = taste
            if conditions.get("preference_match") in {"any", "all"}:
                payload["preference_match"] = conditions["preference_match"]
        try:
            if self.client is None:
                with httpx.Client(timeout=self.timeout) as client:
                    response = self._post(client, payload)
            else:
                response = self._post(self.client, payload)
            response.raise_for_status()
            body = response.json()
            if not isinstance(body.get("request_id"), str):
                raise TypeError("缺少检索回执标识")
            data = RecipeSearchData.model_validate(body["data"])
            return ScopedRead[RecipeSearchData](scope=value.scope, data=data)
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return ScopedRead[RecipeSearchData](
                scope=value.scope,
                error=ErrorBody(
                    code="RECIPE_SEARCH_FAILED", message="菜谱检索服务不可用或响应无效"
                ),
            )

    def _post(self, client, payload):
        return client.post(
            f"{self.endpoint}/v1/recipes/search",
            json=payload,
            timeout=self.timeout,
            headers={"Authorization": f"Bearer {self.token.get_secret_value()}"},
        )


class ToolExecutor:
    """逻辑工具调用先登记稳定 ID。未知写入由原操作标识对账。"""

    def __init__(
        self,
        directory: Path,
        request_id: str,
        context_id: str,
        transport: Callable[[str, ToolInput], dict],
        *,
        reconcile: Callable[[str, ToolInput], dict | None] | None = None,
        request_id_from_grant: bool = False,
    ):
        self.directory = directory.resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.request_id, self.context_id = request_id, context_id
        self.transport, self.reconcile = transport, reconcile
        # MCP 中转下业务回执的 request_id 由 relay 按 grant 绑定下发，与本轮 invocation
        # 不同源；此时只校验结构与本轮上下文绑定，不再比对 request_id。
        self.request_id_from_grant = request_id_from_grant
        self._lock = Lock()

    def execute(
        self,
        tool: str,
        business: dict,
        *,
        logical_id: str,
        reconcile_only: bool = False,
    ) -> BusinessResult:
        with self._lock:
            return self._execute(
                tool, business, logical_id=logical_id, reconcile_only=reconcile_only
            )

    def _execute(
        self, tool: str, business: dict, *, logical_id: str, reconcile_only: bool
    ) -> BusinessResult:
        key = digest([self.context_id, self.request_id, logical_id])
        path = self.directory / f"{key}.json"
        call = prepare_tool_call(
            tool,
            business,
            execution_id=f"exec_{key[:40]}",
            operation_id=f"op_{key[:40]}" if tool in WRITE_TOOLS else None,
        )
        checkpoint = ToolCheckpoint(
            tool=tool, call=call, call_hash=digest(call.model_dump(mode="json"))
        )
        existed = path.exists()
        if existed:
            saved = json.loads(path.read_text(encoding="utf-8"))
            if ToolCheckpoint.model_validate(saved["checkpoint"]) != checkpoint:
                raise ValueError("EXECUTION_CONFLICT")
            if saved.get("result") is not None:
                return self._validate(tool, call, saved["result"])
        else:
            if reconcile_only:
                return self._unknown()
            # 并发相同登记只允许相同内容，跨 worker 认领仍由业务租约控制。
            FileCheckpointSaver._write(
                path,
                {"checkpoint": checkpoint.model_dump(mode="json"), "result": None},
                replace=False,
            )
        try:
            if existed and tool in WRITE_TOOLS:
                recovered = (
                    self.reconcile(tool, call) if self.reconcile is not None else None
                )
                if recovered is None:
                    return self._unknown()
                result = self._validate(tool, call, recovered)
                if not result.ok and result.error.code == "NOT_STARTED":
                    if reconcile_only:
                        return result
                    result = self._validate(tool, call, self.transport(tool, call))
            else:
                if reconcile_only:
                    return self._unknown()
                result = self._validate(tool, call, self.transport(tool, call))
        except (OSError, httpx.HTTPError, ValueError):
            return self._unknown()
        if not result.ok and result.error.code == "OUTCOME_UNKNOWN":
            return result
        FileCheckpointSaver._write(
            path,
            {
                "checkpoint": checkpoint.model_dump(mode="json"),
                "result": result.model_dump(mode="json"),
            },
        )
        return result

    def _validate(self, tool, call, result):
        if self.request_id_from_grant:
            # MCP 中转的身份由 grant 绑定：relay 用 grant 上的 request_id/context_id 构造
            # 下行投递，业务回执不可能等于本轮 invocation 的标识。这里只校验输出结构与
            # 工具级绑定（结果引用、版本、内容哈希），本轮相关性由 execution_id 承载。
            result = WIRE_OUTPUTS[tool].model_validate(result)
            validate_result_binding(tool, call, result)
        else:
            result = validate_business_result(tool, result, request_id=self.request_id)
            validate_result_binding(tool, call, result, context_id=self.context_id)
        return result

    def _unknown(self):
        return BusinessResult(
            ok=False,
            request_id=self.request_id,
            data=None,
            error=ErrorBody(
                code="OUTCOME_UNKNOWN", message="工具回执未确认，请沿原操作标识对账"
            ),
        )

    def read_context(
        self, value: MealInput, *, refresh=False
    ) -> ScopedRead[ContextResult]:
        if (
            value.request.request_id != self.request_id
            or value.request.context_id != self.context_id
        ):
            raise ValueError("工具执行器与本轮请求不匹配")
        logical_id = f"context:{value.scope.input_version}"
        if refresh:
            logical_id += ":refresh"
        result = self.execute("fridge_context", {}, logical_id=logical_id)
        if not result.ok:
            return ScopedRead[ContextResult](scope=value.scope, error=result.error)
        return ScopedRead[ContextResult](
            scope=value.scope, data=ContextResult.model_validate(result.data)
        )
