"""本地业务（T 服务）HTTP 客户端。

调用目标只来自固定分派表，业务参数原样透传；返回必须通过 bridge 契约校验后才会被
回执。传输失败、非 2xx 与不符契约的返回一律记为「结果未知」，绝不臆造成功或失败，
以免把配置错误写成不可撤销的终态结果。
"""

import httpx
from fridge_bridge.business import validate_business_result, validate_result_binding
from fridge_bridge.contracts import BusinessResult, ErrorBody, ToolInput
from pydantic import SecretStr, ValidationError

from connector_app.dispatch import LOOKUP_PATH, ToolRoute

# 本地业务返回的判定
OK = "ok"  # 明确成功，data 非空
ERROR = "error"  # 明确业务失败，error 非空
UNKNOWN = "unknown"  # 传输／服务失败，稍后按原标识重试或对账
INVALID = "invalid"  # 本地返回不符契约，不写回执

# 写工具对账结果
COMMITTED = "committed"  # 本地已提交该 operation_id
NOT_STARTED = "not_started"  # 本地确认未执行，可按原标识重试
LOOKUP_UNKNOWN = "unknown"


class ExecutionOutcome:
    """一次本地工具调用的判定与（可能的）业务结果。"""

    def __init__(self, state: str, result: BusinessResult | None = None, detail: str = ""):
        self.state = state
        self.result = result
        self.detail = detail

    def __repr__(self) -> str:
        return f"ExecutionOutcome(state={self.state!r}, detail={self.detail!r})"


class LookupOutcome:
    """一次写工具对账的判定。"""

    def __init__(self, state: str, result: BusinessResult | None = None, detail: str = ""):
        self.state = state
        self.result = result
        self.detail = detail

    def __repr__(self) -> str:
        return f"LookupOutcome(state={self.state!r}, detail={self.detail!r})"


class BusinessClient:
    def __init__(self, client: httpx.Client, token: SecretStr | str):
        self._client = client
        self._token = token.get_secret_value() if isinstance(token, SecretStr) else token

    def close(self) -> None:
        self._client.close()

    def healthy(self, path: str) -> bool:
        try:
            response = self._client.get(path, headers=self._headers())
        except httpx.HTTPError:
            return False
        return 200 <= response.status_code < 300

    def execute(
        self,
        route: ToolRoute,
        *,
        execution_id: str,
        operation_id: str | None,
        request_id: str,
        context_id: str,
        arguments: dict,
    ) -> ExecutionOutcome:
        payload = {
            "execution_id": execution_id,
            "operation_id": operation_id,
            "request_id": request_id,
            "context_id": context_id,
            "tool": route.tool,
            "business": arguments,
        }
        try:
            response = self._client.post(route.execute_path, json=payload, headers=self._headers())
        except httpx.HTTPError as exc:
            return ExecutionOutcome(UNKNOWN, detail=f"TRANSPORT:{type(exc).__name__}")
        if not 200 <= response.status_code < 300:
            return ExecutionOutcome(UNKNOWN, detail=f"HTTP:{response.status_code}")
        return self._envelope(
            route,
            response,
            execution_id=execution_id,
            operation_id=operation_id,
            request_id=request_id,
            context_id=context_id,
            arguments=arguments,
        )

    def lookup(
        self,
        route: ToolRoute,
        *,
        execution_id: str,
        operation_id: str,
        request_id: str,
        context_id: str,
        arguments: dict,
    ) -> LookupOutcome:
        params = {"tool": route.tool, "execution_id": execution_id}
        try:
            response = self._client.get(
                LOOKUP_PATH.format(operation_id=operation_id),
                params=params,
                headers=self._headers(),
            )
        except httpx.HTTPError as exc:
            return LookupOutcome(LOOKUP_UNKNOWN, detail=f"TRANSPORT:{type(exc).__name__}")
        if response.status_code == 404:
            return LookupOutcome(NOT_STARTED)
        if not 200 <= response.status_code < 300:
            return LookupOutcome(LOOKUP_UNKNOWN, detail=f"HTTP:{response.status_code}")
        try:
            body = response.json()
        except ValueError:
            return LookupOutcome(LOOKUP_UNKNOWN, detail="BODY:not-json")
        if not isinstance(body, dict):
            return LookupOutcome(LOOKUP_UNKNOWN, detail="BODY:not-object")
        state = body.get("state")
        if state == "not_started":
            return LookupOutcome(NOT_STARTED)
        if state != "committed":
            return LookupOutcome(LOOKUP_UNKNOWN, detail=f"STATE:{state}")
        envelope = body.get("result")
        if not isinstance(envelope, dict):
            return LookupOutcome(LOOKUP_UNKNOWN, detail="BODY:missing-result")
        outcome = self._envelope_from(
            route,
            envelope,
            execution_id=execution_id,
            operation_id=operation_id,
            request_id=request_id,
            context_id=context_id,
            arguments=arguments,
        )
        if outcome.state in {OK, ERROR}:
            return LookupOutcome(COMMITTED, result=outcome.result)
        return LookupOutcome(LOOKUP_UNKNOWN, detail=outcome.detail)

    # ---- 契约校验 ----

    def _envelope(self, route, response, **context) -> ExecutionOutcome:
        try:
            body = response.json()
        except ValueError:
            return ExecutionOutcome(UNKNOWN, detail="BODY:not-json")
        if not isinstance(body, dict):
            return ExecutionOutcome(UNKNOWN, detail="BODY:not-object")
        return self._envelope_from(route, body, **context)

    def _envelope_from(self, route, body, **context) -> ExecutionOutcome:
        request_id = context["request_id"]
        try:
            result = BusinessResult(
                ok=body.get("ok"),
                request_id=request_id,
                data=body.get("data"),
                error=ErrorBody.model_validate(body["error"]) if body.get("error") else None,
            )
        except ValidationError:
            return ExecutionOutcome(INVALID, detail="CONTRACT:envelope")
        try:
            call = ToolInput(
                execution_id=context["execution_id"],
                operation_id=context["operation_id"],
                business=context["arguments"],
            )
            validate_business_result(
                route.tool, result.model_dump(mode="json"), request_id=request_id
            )
            validate_result_binding(route.tool, call, result, context_id=context["context_id"])
        except ValueError as exc:
            return ExecutionOutcome(INVALID, detail=f"CONTRACT:{type(exc).__name__}")
        return ExecutionOutcome(OK if result.ok else ERROR, result=result)

    def _headers(self) -> dict[str, str]:
        return {"authorization": f"Bearer {self._token}"}
