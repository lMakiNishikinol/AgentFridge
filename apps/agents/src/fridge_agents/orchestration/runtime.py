"""高代码调用层。身份及作用域由调用适配器注入。"""

from collections.abc import Callable
from datetime import UTC, datetime
from threading import Lock

from fridge_bridge.contracts import ErrorBody, digest
from fridge_bridge.runtime import (
    EntryResponse,
    NightRequest,
    ReviewerRequest,
    RuntimeResponse,
    correlate_runtime,
)
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END
from langgraph.types import Command

from fridge_agents.errors import AgentFailure
from fridge_agents.orchestration.graph import _response, build_night_graph
from fridge_agents.orchestration.main import (
    MainInput,
    MainReply,
    MainServices,
    build_main_graph,
)
from fridge_agents.orchestration.tools import OrchestrationTools
from fridge_agents.vision.schemas import VisionInput


class AgentRuntime:
    """可替换 checkpointer，支持首次运行、重放及当前等待回合续接。"""

    def __init__(
        self,
        tools: OrchestrationTools,
        services: MainServices | None = None,
        *,
        checkpointer=None,
        reviewer: Callable[[ReviewerRequest], RuntimeResponse] | None = None,
        commit_night: Callable[[NightRequest, object], RuntimeResponse] | None = None,
        clock: Callable[[], datetime] | None = None,
    ):
        self.tools = tools
        self.checkpointer = checkpointer if checkpointer is not None else InMemorySaver()
        self.main = build_main_graph(tools, services).compile(checkpointer=self.checkpointer)
        self.reviewer = reviewer
        self.commit_night = commit_night
        night = build_night_graph(tools)
        night.add_node("commit_night", self._commit_night)
        night.add_edge("prepare_night_response", "commit_night")
        night.add_edge("commit_night", END)
        self.night_graph = night.compile(checkpointer=self.checkpointer)
        self.clock = clock or (lambda: datetime.now(UTC))
        self._locks = {}
        self._lock_guard = Lock()

    @staticmethod
    def config(value: MainInput):
        key = digest([value.scope.household_id, value.request.thread_id, value.request.task_id])
        return {"configurable": {"thread_id": key}}

    def _expired(self, request):
        return self.clock() >= request.execution_not_after

    def plan(self, value: MainInput | dict) -> EntryResponse:
        value = MainInput.model_validate(value)
        with self._thread_lock(value):
            return self._plan(value)

    def _thread_lock(self, value):
        return self._key_lock(self.config(value)["configurable"]["thread_id"])

    def _key_lock(self, key):
        with self._lock_guard:
            return self._locks.setdefault(key, Lock())

    def _plan(self, value: MainInput) -> EntryResponse:
        config = self.config(value)
        previous = self.main.get_state(config)
        if previous.values:
            stored = MainInput.model_validate(previous.values["input"])
            if stored != value:
                raise ValueError("TASK_INPUT_CONFLICT")
            if not previous.next:
                return EntryResponse.model_validate(previous.values["response"])
            if previous.next == ("wait_for_reply",):
                return EntryResponse.model_validate(previous.values["response"])
            if self._expired(stored.request):
                raise ValueError("EXECUTION_EXPIRED")
            result = self.main.invoke(None, config)
        else:
            if self._expired(value.request):
                return EntryResponse(
                    **_response(
                        value.request,
                        error=ErrorBody(
                            code="EXECUTION_EXPIRED",
                            message="本次调用已过执行期限",
                        ),
                    ).model_dump(),
                    domain="main",
                    stage="failed",
                )
            result = self.main.invoke({"input": value}, config)
        return EntryResponse.model_validate(result["response"])

    def resume(self, value: MainInput | dict, reply: MainReply | dict) -> EntryResponse:
        value, reply = MainInput.model_validate(value), MainReply.model_validate(reply)
        with self._thread_lock(value):
            return self._resume(value, reply)

    def _resume(self, value: MainInput, reply: MainReply) -> EntryResponse:
        config = self.config(value)
        snapshot = self.main.get_state(config)
        if not snapshot.values:
            raise ValueError("TASK_NOT_WAITING")
        waiting = MainInput.model_validate(snapshot.values["input"])
        if waiting.request == reply.request and waiting.scope == reply.scope:
            if snapshot.values.get("last_reply") != reply.model_dump(mode="json"):
                raise ValueError("TASK_INPUT_CONFLICT")
            if not snapshot.next or snapshot.next == ("wait_for_reply",):
                return EntryResponse.model_validate(snapshot.values["response"])
            if self._expired(reply.request):
                raise ValueError("EXECUTION_EXPIRED")
            result = self.main.invoke(None, config)
            return EntryResponse.model_validate(result["response"])
        if snapshot.next != ("wait_for_reply",):
            raise ValueError("TASK_NOT_WAITING")
        reply.validate_against(waiting)
        if self._expired(reply.request):
            raise ValueError("EXECUTION_EXPIRED")
        result = self.main.invoke(Command(resume=reply.model_dump(mode="json")), config)
        return EntryResponse.model_validate(result["response"])

    def recognize(self, request: VisionInput | dict):
        request = VisionInput.model_validate(request)
        result = self.tools.recognize.invoke({"request": request})
        if result.error is not None:
            raise AgentFailure(result.error.code, result.error.message)
        return result.response

    def review(self, request: ReviewerRequest | dict) -> RuntimeResponse:
        request = ReviewerRequest.model_validate(request)
        if self._expired(request):
            return _response(
                request, error=ErrorBody(code="EXECUTION_EXPIRED", message="复核调用已过执行期限")
            )
        if self.reviewer is None:
            return _response(
                request, error=ErrorBody(code="CONTRACT_NOT_ENABLED", message="独立复核暂未接入")
            )
        response = RuntimeResponse.model_validate(self.reviewer(request))
        correlate_runtime(request, response)
        return response

    def night(self, request: NightRequest | dict) -> RuntimeResponse:
        request = NightRequest.model_validate(request)
        key = digest(["night", request.context_id, request.task_id, request.batch_id])
        with self._key_lock(key):
            return self._night(request, {"configurable": {"thread_id": key}})

    def _night(self, request, config):
        snapshot = self.night_graph.get_state(config)
        if snapshot.values:
            if NightRequest.model_validate(snapshot.values["request"]) != request:
                raise ValueError("NIGHT_BATCH_CONFLICT")
            if not snapshot.next:
                return RuntimeResponse.model_validate(snapshot.values["response"])
        if self._expired(request):
            return _response(
                request, error=ErrorBody(code="EXECUTION_EXPIRED", message="夜间调用已过执行期限")
            )
        result = self.night_graph.invoke(None if snapshot.values else {"request": request}, config)
        return RuntimeResponse.model_validate(result["response"])

    def _commit_night(self, state):
        if state["response"] is not None:
            return {}
        request = state["request"]
        if self.commit_night is None:
            return {
                "response": _response(
                    request, error=ErrorBody(code="CONTRACT_NOT_ENABLED", message="夜间偏好写回暂未接入")
                )
            }
        if self._expired(request):
            return {
                "response": _response(
                    request, error=ErrorBody(code="EXECUTION_EXPIRED", message="夜间写回已过执行期限")
                )
            }
        # 提取结果已经 checkpoint；写回适配器须用稳定 operation_id 对账。
        response = RuntimeResponse.model_validate(self.commit_night(request, state["result"].inference))
        correlate_runtime(request, response)
        return {"response": response}
