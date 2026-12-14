"""高代码调用层。身份及作用域由调用适配器注入。"""

from collections.abc import Callable
from datetime import UTC, datetime
from threading import Lock

from fridge_bridge.contracts import ErrorBody, digest
from fridge_bridge.runtime import (
    EntryResponse,
    NightRequest,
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
from fridge_agents.planning.conditions_model import extract_conditions
from fridge_agents.orchestration.tools import OrchestrationTools
from fridge_agents.vision.schemas import VisionInput


def _merge_condition_maps(old: dict, new: dict) -> dict:
    merged = {**old, **new}
    for key, value in new.items():
        if isinstance(value, dict) and isinstance(old.get(key), dict):
            merged[key] = {**old[key], **value}
    return merged


class AgentRuntime:
    """可替换 checkpointer，支持首次运行、重放及当前等待回合续接。"""

    def __init__(
        self,
        tools: OrchestrationTools,
        services: MainServices | None = None,
        *,
        checkpointer=None,
        commit_night: Callable[[NightRequest, object], RuntimeResponse] | None = None,
        reconcile_night: Callable[[NightRequest, object], RuntimeResponse]
        | None = None,
        night_compute=None,
        clock: Callable[[], datetime] | None = None,
    ):
        self.tools = tools
        self.checkpointer = (
            checkpointer if checkpointer is not None else InMemorySaver()
        )
        self.main = build_main_graph(services).compile(
            checkpointer=self.checkpointer
        )
        self.commit_night = commit_night
        self.reconcile_night = reconcile_night
        self.night_compute = night_compute
        night = build_night_graph(tools)
        night.add_node("commit_night", self._commit_night)
        night.add_edge("prepare_night_response", "commit_night")
        night.add_edge("commit_night", END)
        self.night_graph = night.compile(checkpointer=self.checkpointer)
        self.clock = clock or (lambda: datetime.now(UTC))
        self._locks = {}
        self._lock_guard = Lock()
        # 会话级当次条件：改口只说“四个人”时，之前给的厨具/时长必须保留。
        self._conditions = {}
        self._conds: dict[str, dict] = {}

    @staticmethod
    def config(value: MainInput):
        # 会话级 checkpoint：同一会话的每轮 task_id 不同，key 里带 task_id 会让补答
        # 永远落在新图上，上一轮的补问就接不上了。
        key = digest([value.scope.household_id, value.request.thread_id])
        return {"configurable": {"thread_id": key}}

    def _expired(self, request):
        return self.clock() >= request.execution_not_after

    def plan(self, value: MainInput | dict) -> EntryResponse:
        value = MainInput.model_validate(value)
        # One structured extraction per user turn; history is supplied in one DTO input.
        parsed = extract_conditions([*value.request.history, value.request.query])
        key = digest([value.scope.household_id, value.request.thread_id])
        prior = self._conds.get(key) or {}
        conditions = _merge_condition_maps(prior, parsed)
        conditions = _merge_condition_maps(conditions, value.conditions)
        value = value.model_copy(update={"conditions": conditions})
        with self._thread_lock(value):
            result = self._plan(value)
            self._remember_conditions(value)
            return result

    def _remember_conditions(self, value: MainInput) -> None:
        key = digest([value.scope.household_id, value.request.thread_id])
        prior = self._conds.get(key) or {}
        merged = _merge_condition_maps(prior, value.conditions or {})
        if merged:
            self._conds[key] = merged


    def _thread_lock(self, value):
        return self._key_lock(self.config(value)["configurable"]["thread_id"])

    def _key_lock(self, key):
        with self._lock_guard:
            return self._locks.setdefault(key, Lock())

    def _round_receipts(self, config, snapshot):
        receipts = dict(snapshot.values.get("round_receipts", {}))
        if len(receipts) >= len(snapshot.values.get("user_turns", [])):
            return receipts
        # 兼容尚未保存逐轮回执的旧 checkpoint，仅重放历史中确实完成的响应。
        for previous in self.main.get_state_history(config):
            response = previous.values.get("response")
            value = previous.values.get("input")
            if response is None or value is None:
                continue
            value = MainInput.model_validate(value)
            response = EntryResponse.model_validate(response)
            if value.request.request_id == response.request_id:
                correlate_runtime(value.request, response)
                receipts.setdefault(
                    value.request.request_id,
                    {
                        "input": value.model_dump(mode="json"),
                        "reply": previous.values.get("last_reply"),
                        "response": response.model_dump(mode="json"),
                    },
                )
        return receipts

    def _persist_conditions(self, config) -> None:
        """把本轮条件合并式写回 checkpoint：update_state 是整值替换，必须先读旧值。"""
        try:
            values = self.main.get_state(config).values or {}
            raw = values.get("input") or {}
            conditions = raw.get("conditions") if isinstance(raw, dict) else None
            if not conditions:
                return
            old = values.get("session_conditions") or {}
            merged = {**old, **conditions}
            merged["c_planning"] = {
                **(old.get("c_planning") or {}),
                **(conditions.get("c_planning") or {}),
            }
            self.main.update_state(config, {"session_conditions": merged})
        except Exception:  # noqa: BLE001 -- 旁路写入失败不影响本轮结果
            pass

    def _plan(self, value: MainInput) -> EntryResponse:
        config = self.config(value)
        previous = self.main.get_state(config)
        # 多轮条件必须累积：补答只带本轮原话时，把已保存回合里的当次条件并回来，
        # 否则“先说人数、再说厨具”会互相覆盖，缺项在 people↔equipment 之间来回摆。
        if previous.values and value.request.reply_to_request_id is not None:
            raw = previous.values.get("input")
            stored_conditions = (
                MainInput.model_validate(raw).conditions if raw else {}
            ) or {}
            value = value.model_copy(
                update={"conditions": {**stored_conditions, **value.conditions}}
            )
        if previous.values:
            receipt = self._round_receipts(config, previous).get(
                value.request.request_id
            )
            if receipt is not None:
                if MainInput.model_validate(receipt["input"]) != value:
                    raise ValueError("TASK_INPUT_CONFLICT")
                return EntryResponse.model_validate(receipt["response"])
            stored = MainInput.model_validate(previous.values["input"])
            if stored == value:
                if not previous.next or previous.next == ("wait_for_reply",):
                    return EntryResponse.model_validate(previous.values["response"])
                if self._expired(stored.request):
                    raise ValueError("EXECUTION_EXPIRED")
                result = self.main.invoke(None, config)
                return EntryResponse.model_validate(result["response"])
            # 同一会话的下一轮：后端每轮都新建 task_id，但会话（thread）不变。
            # 若上一轮停在 wait_for_reply 且本轮声明 reply_to_request_id 指向它，
            # 就按补答续接；否则按新一轮重建图状态。
            parked = previous.next
            if parked == ("wait_for_reply",) and (
                value.request.reply_to_request_id == stored.request.request_id
            ):
                reply = MainReply(
                    request=value.request,
                    scope=value.scope,
                    # 补答只带本轮原话；把已保存回合的当次条件并回来，
                    # 否则“先说人数、再说厨具”会互相覆盖。
                    conditions={
                        **(stored.conditions or {}),
                        **value.conditions,
                    },
                )
                return self._resume_locked(value, reply, config=config, previous=previous)
            if parked == ("wait_for_reply",):
                raise ValueError("TASK_INPUT_CONFLICT")
            if value.scope.input_version <= stored.scope.input_version:
                raise ValueError("TASK_INPUT_CONFLICT")
            if self._expired(value.request):
                raise ValueError("EXECUTION_EXPIRED")
            # 补答落到已结束的回合时，按上一轮的路由与当次条件重跑该分支：
            # 只拿本轮原话做规则路由会把「晚餐，一人食」判成普通查询。
            # 上一轮的路由在 MainState 里是 `routes` 列表（没有 `route` 键）；
            # 只有单分支能可靠还原，多分支仍交回原路由（"auto" 会真实重跑一次路由）。
            if value.request.reply_to_request_id == stored.request.request_id:
                decided = previous.values.get("routes")
                routes = decided if isinstance(decided, list) else []
                previous_route = (
                    routes[0] if len(routes) == 1 else value.route
                )
                value = value.model_copy(
                    update={
                        "route": previous_route,
                        "conditions": _merge_condition_maps(
                            previous.values.get("session_conditions", {}),
                            value.conditions,
                        ),
                    }
                )
            result = self.main.invoke({"input": value}, config)
            return EntryResponse.model_validate(result["response"])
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
        parsed = extract_conditions([*reply.request.history, reply.request.query])
        reply_conditions = _merge_condition_maps(value.conditions or {}, reply.conditions or {})
        reply_conditions = _merge_condition_maps(reply_conditions, parsed)
        if reply_conditions != (reply.conditions or {}):
            reply = reply.model_copy(update={"conditions": reply_conditions})
        with self._thread_lock(value):
            return self._resume(value, reply)

    def _resume_locked(self, value: MainInput, reply: MainReply, *, config, previous):
        """在已持有线程锁的情况下续接补答（`_plan` 直接带 reply 进来时用）。"""
        waiting = MainInput.model_validate(previous.values["input"])
        reply.validate_against(waiting)
        if self._expired(reply.request):
            raise ValueError("EXECUTION_EXPIRED")
        receipts = self._round_receipts(config, previous)
        result = self.main.invoke(
            Command(
                resume=reply.model_dump(mode="json"),
                update={"round_receipts": receipts},
            ),
            config,
        )
        return EntryResponse.model_validate(result["response"])

    def _resume(self, value: MainInput, reply: MainReply) -> EntryResponse:
        config = self.config(value)
        snapshot = self.main.get_state(config)
        if not snapshot.values:
            raise ValueError("TASK_NOT_WAITING")
        waiting = MainInput.model_validate(snapshot.values["input"])
        receipts = self._round_receipts(config, snapshot)
        anchor = receipts.get(value.request.request_id)
        if value != waiting and (
            anchor is None or MainInput.model_validate(anchor["input"]) != value
        ):
            raise ValueError("TASK_INPUT_CONFLICT")
        receipt = receipts.get(reply.request.request_id)
        if receipt is not None:
            if receipt["reply"] != reply.model_dump(mode="json"):
                raise ValueError("TASK_INPUT_CONFLICT")
            return EntryResponse.model_validate(receipt["response"])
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
        reply.validate_history(receipts)
        reply.validate_against(waiting)
        if self._expired(reply.request):
            raise ValueError("EXECUTION_EXPIRED")
        result = self.main.invoke(
            Command(
                resume=reply.model_dump(mode="json"),
                update={"round_receipts": receipts},
            ),
            config,
        )
        return EntryResponse.model_validate(result["response"])

    def recognize(self, request: VisionInput | dict):
        request = VisionInput.model_validate(request)
        result = self.tools.recognize.invoke({"request": request})
        if result.error is not None:
            raise AgentFailure(result.error.code, result.error.message)
        return result.response

    def compute_night(self, workset):
        if self.night_compute is None:
            raise AgentFailure("CONTRACT_NOT_ENABLED", "夜间学习 V2 尚未装配")
        with self._key_lock(workset.snapshot_ref):
            return self.night_compute(workset)

    def night(self, request: NightRequest | dict) -> RuntimeResponse:
        request = NightRequest.model_validate(request)
        key = digest(["night", request.context_id, request.task_id, request.batch_id])
        with self._key_lock(key):
            return self._night(request, {"configurable": {"thread_id": key}})

    def _night(self, request, config):
        snapshot = self.night_graph.get_state(config)
        pending = False
        if snapshot.values:
            if NightRequest.model_validate(snapshot.values["request"]) != request:
                raise ValueError("NIGHT_BATCH_CONFLICT")
            extracted = snapshot.values.get("result")
            response = snapshot.values.get("response")
            pending = (
                extracted is not None
                and extracted.inference is not None
                and (
                    self._unknown_outcome(response)
                    or (response is None and snapshot.next == ("commit_night",))
                )
            )
            if pending:
                if response is None:
                    # 回调异常或进程中断后，commit 节点可能已发送，须沿原操作对账。
                    response = _response(
                        request,
                        error=ErrorBody(
                            code="OUTCOME_UNKNOWN",
                            message="夜间写回结果未确认，请沿原操作标识对账",
                        ),
                    )
                if snapshot.values.get("response") is None or not snapshot.next:
                    self.night_graph.update_state(
                        config, {"response": response}, as_node="prepare_night_response"
                    )
                if self._expired(request) and self.reconcile_night is None:
                    return RuntimeResponse.model_validate(response)
            elif not snapshot.next:
                return RuntimeResponse.model_validate(response)
        if self._expired(request) and not pending:
            return _response(
                request,
                error=ErrorBody(
                    code="EXECUTION_EXPIRED", message="夜间调用已过执行期限"
                ),
            )
        result = self.night_graph.invoke(
            None if snapshot.values else {"request": request}, config
        )
        return RuntimeResponse.model_validate(result["response"])

    @staticmethod
    def _unknown_outcome(response):
        if response is None:
            return False
        response = RuntimeResponse.model_validate(response)
        return response.error is not None and response.error.code == "OUTCOME_UNKNOWN"

    def _commit_night(self, state):
        pending = state["result"].inference is not None and self._unknown_outcome(
            state["response"]
        )
        if state["response"] is not None and not pending:
            return {}
        request = state["request"]
        commit = self.commit_night
        if self._expired(request) and pending:
            # 过期后只能只读对账，禁止通过普通写回回调重新发送。
            commit = self.reconcile_night
            if commit is None:
                return {}
        elif self._expired(request):
            return {
                "response": _response(
                    request,
                    error=ErrorBody(
                        code="EXECUTION_EXPIRED", message="夜间写回已过执行期限"
                    ),
                )
            }
        if commit is None:
            if pending:
                return {}
            return {
                "response": _response(
                    request,
                    error=ErrorBody(
                        code="CONTRACT_NOT_ENABLED", message="夜间偏好写回暂未接入"
                    ),
                )
            }
        # 提取结果已经 checkpoint；写回适配器须用稳定 operation_id 对账。
        response = RuntimeResponse.model_validate(
            commit(request, state["result"].inference)
        )
        correlate_runtime(request, response)
        return {"response": response}
