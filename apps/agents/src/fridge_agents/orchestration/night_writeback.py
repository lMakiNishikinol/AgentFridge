"""⑤ T07 ``fridge_profile_commit`` 写回与只读对账适配。

runtime 的 ``commit_night`` 回调签名是 ``(NightRequest, InferencePayload)``，
写回必须使用稳定的逻辑操作标识，才能在同一批次被重试或过期后沿原操作对账。
未知结果一律保持 ``OUTCOME_UNKNOWN`` 交给调度器，不在本层改写为成功或新错误码。
"""

from collections.abc import Callable
from dataclasses import dataclass

from fridge_bridge.business import InferencePayload
from fridge_bridge.contracts import ID
from fridge_bridge.runtime import NightRequest, RuntimeResponse

from fridge_agents.orchestration.transport.adapters import ToolExecutor

PROFILE_COMMIT_TOOL = "fridge_profile_commit"
OUTCOME_TEXT = {"changed": "已变更", "no_change": "无变更"}

# 执行器可以按批现建（ToolExecutor 绑定 request_id 与 context_id），也可以直接给实例。
ExecutorSource = ToolExecutor | Callable[[NightRequest], ToolExecutor]
NightWriter = Callable[[NightRequest, InferencePayload], RuntimeResponse]


@dataclass(frozen=True)
class NightCommitTarget:
    """已复核 ``profile_inference`` 提案的绑定，由本地调度从 T02 与复核回执提供。

    T07 的 ``payload_hash`` 覆盖整个提案（含 sources 与 expected_versions），
    无法只凭 InferencePayload 重算，因此必须由调度的回执侧显式注入。
    """

    result_ref: ID
    expected_proposal_version: int
    payload_hash: str


def _response(
    request: NightRequest,
    *,
    reply: str | None = None,
    result_ref: str | None = None,
    error=None,
) -> RuntimeResponse:
    return RuntimeResponse(
        request_id=request.request_id,
        task_id=request.task_id,
        invocation_id=request.invocation_id,
        state="failed" if error is not None else "succeeded",
        reply=reply,
        result_ref=result_ref,
        review_status="not_required",
        missing_fields=[],
        error=error,
    )


def _executor_for(executor: ExecutorSource, request: NightRequest) -> ToolExecutor:
    resolved = executor(request) if callable(executor) else executor
    if (resolved.request_id, resolved.context_id) != (
        request.request_id,
        request.context_id,
    ):
        raise ValueError("夜间写回执行器与本批请求不匹配")
    return resolved


def _business(request: NightRequest, target: NightCommitTarget) -> dict:
    """T07 业务入参：提案绑定来自 target，批次与画像版本来自本批请求。"""

    return {
        "result_ref": target.result_ref,
        "expected_proposal_version": target.expected_proposal_version,
        "payload_hash": target.payload_hash,
        "batch_id": request.batch_id,
        "expected_profile_version": request.expected_profile_version,
    }


def _writer(
    executor: ExecutorSource,
    target: NightCommitTarget,
    *,
    reconcile_only: bool,
) -> NightWriter:
    def write(request: NightRequest, payload: InferencePayload) -> RuntimeResponse:
        request = NightRequest.model_validate(request)
        payload = InferencePayload.model_validate(payload)
        result = _executor_for(executor, request).execute(
            PROFILE_COMMIT_TOOL,
            _business(request, target),
            logical_id=f"night-commit:{request.batch_id}",
            reconcile_only=reconcile_only,
        )
        if not result.ok:
            # 含 OUTCOME_UNKNOWN：原样交给调度器，等待沿原操作标识对账。
            return _response(request, error=result.error)
        # 结果数据在具体工具信封里是模型实例，这里统一取 JSON 视图再读字段。
        data = result.model_dump(mode="json").get("data") or {}
        outcome = OUTCOME_TEXT.get(data.get("outcome"), "结果未知")
        return _response(
            request,
            reply=(
                f"偏好推测{outcome}，共{len(payload.inferred_updates)}项，"
                f"画像版本{data.get('profile_version')}"
            ),
            result_ref=data.get("result_ref"),
        )

    return write


def build_commit_night(executor: ExecutorSource, target: NightCommitTarget) -> NightWriter:
    """正常写回：先按稳定逻辑标识登记，再调用 T07。"""

    return _writer(executor, target, reconcile_only=False)


def build_reconcile_night(executor: ExecutorSource, target: NightCommitTarget) -> NightWriter:
    """只读对账：``reconcile_only=True``，不新登记也不重发写入。"""

    return _writer(executor, target, reconcile_only=True)
