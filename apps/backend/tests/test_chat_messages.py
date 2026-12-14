"""用户发消息 → W08 异步受理（202 + task_id）→ 云端 R02 → 落库，前端轮询任务。

全部用假 CloudRuntimePort 注入，禁止任何真实网络：云端调用次数、入参与终态都由
替身给出，落库结果直接查库断言。发送端点只回排队回执，因此每条用例都按契约
（202 + 轮询 ``/api/v1/tasks/{task_id}`` 到终态 + 读会话消息）验证真实结果。
未启用分支刻意不覆盖依赖，用于验证真实装配的 ``DisabledCloudRuntime`` 会把
``CONTRACT_NOT_ENABLED`` 落到 Job 上，而不是伪造成功回复。
"""

import time

import pytest
from fridge_bridge.runtime import EntryResponse, PlannerRequest
from sqlalchemy import select

from app.chat.models import Conversation, Message
from app.core.errors import AppError
from app.integration.ports import DisabledCloudRuntime
from app.jobs.dependencies import get_cloud_runtime
from app.jobs.models import Job, JobInvocation
from app.sessions.models import Household
from tests.test_food_workspace import headers

pytestmark = pytest.mark.postgres

URL = "/api/v1/chat/conversations/main/a3f18c02/messages"
TASK_URL = "/api/v1/tasks/{}"
PENDING_STATES = {"queued", "running"}


class FakeRuntime:
    """云端替身：记录入参，按预设终态回答，或抛出指定 AppError。"""

    def __init__(
        self,
        *,
        state="succeeded",
        reply="今晚吃番茄炒蛋",
        missing=(),
        result_ref=None,
        error=None,
        observe=None,
    ):
        self.state = state
        self.reply = reply
        self.missing = list(missing)
        self.result_ref = result_ref
        self.error = error
        # 云端调用发生时回读一次任务态，用来证明 queued → running 的推进。
        self.observe = observe
        self.observed: list[str] = []
        self.calls: list[tuple[PlannerRequest, str | None, int | None]] = []

    async def plan(
        self,
        request: PlannerRequest,
        *,
        household_id: str | None = None,
        input_version: int | None = None,
    ) -> EntryResponse:
        self.calls.append((request, household_id, input_version))
        if self.observe is not None:
            self.observed.append(self.observe(request.task_id))
        if self.error is not None:
            raise self.error
        return EntryResponse(
            request_id=request.request_id,
            task_id=request.task_id,
            invocation_id=request.invocation_id,
            state=self.state,
            reply=self.reply,
            result_ref=self.result_ref,
            review_status="not_required",
            missing_fields=self.missing,
            error=None,
            domain="main",
            stage="planned",
        )


def use_runtime(client, runtime):
    client.app.dependency_overrides[get_cloud_runtime] = lambda: runtime


def task_of(client, task_id):
    response = client.get(TASK_URL.format(task_id))
    assert response.status_code == 200, response.text
    return response.json()["data"]


def settled(client, task_id, timeout=10.0):
    """轮询任务读取端点直到终态；后台执行不会在响应里返回，只能这样拿真实阶段。"""
    deadline = time.monotonic() + timeout
    while True:
        task = task_of(client, task_id)
        if task["state"] not in PENDING_STATES:
            return task
        assert time.monotonic() < deadline, f"任务未在 {timeout}s 内进入终态：{task}"
        time.sleep(0.01)


@pytest.fixture
def conversations(database, identities):
    with database.begin() as db:
        db.add_all(
            [
                Conversation(
                    id="thread_a",
                    household_id=identities["first"],
                    agent="main",
                    route_id="a3f18c02",
                    title="晚餐规划",
                ),
                Conversation(
                    id="thread_other",
                    household_id=identities["second"],
                    agent="main",
                    route_id="a3f18c02",
                    title="其他家庭隐私",
                ),
            ]
        )
        db.flush()
        db.add_all(
            [
                Message(
                    id="msg_z",
                    conversation_id="thread_a",
                    sequence=0,
                    role="user",
                    content="第一条",
                ),
                Message(
                    id="msg_a",
                    conversation_id="thread_a",
                    sequence=1,
                    role="assistant",
                    content="第二条",
                ),
            ]
        )


def stored(database):
    with database() as db:
        return [
            (row.sequence, row.role, row.content, row.task_id)
            for row in db.scalars(
                select(Message)
                .where(Message.conversation_id == "thread_a")
                .order_by(Message.sequence)
            )
        ]


def conversation_state(database):
    with database() as db:
        row = db.get(Conversation, "thread_a")
        return row.version, row.last_task_id, row.updated_at


def household_input_version(database, household_id):
    with database() as db:
        return db.scalar(select(Household.input_version).where(Household.id == household_id))


def job_state(database, task_id):
    with database() as db:
        return db.get(Job, task_id).state


def test_first_message_creates_the_conversation(logged_in, database, identities):
    """新路由的第一条消息建会话：前端不需要先调一个不存在的建会话接口。"""
    client, session = logged_in
    use_runtime(client, FakeRuntime())

    response = client.post(
        "/api/v1/chat/conversations/main/bb12cd34/messages",
        json={"text": "冰箱里有什么"},
        headers=headers(session, "msg_new"),
    )

    assert response.status_code == 202, response.text
    data = response.json()["data"]
    # 受理回执：只有回合/任务标识与排队态，回复要等后台执行完成。
    assert data["state"] == "queued"
    assert (data["reply"], data["proposal"], data["messages"]) == (None, None, [])
    assert data["missing_fields"] == [] and data["task_id"] and data["request_id"]
    task = settled(client, data["task_id"])
    assert task["state"] == "succeeded"
    assert task["result"]["reply"] == "今晚吃番茄炒蛋"
    with database() as db:
        row = db.scalar(
            select(Conversation).where(
                Conversation.household_id == identities["first"],
                Conversation.route_id == "bb12cd34",
            )
        )
        assert row is not None
        assert row.title == "冰箱里有什么"


def test_succeeded_round_persists_reply_and_advances_conversation(
    logged_in, conversations, database, identities
):
    client, session = logged_in
    before = conversation_state(database)
    runtime = FakeRuntime(result_ref="prop_1", observe=lambda task_id: job_state(database, task_id))
    use_runtime(client, runtime)

    response = client.post(URL, json={"text": "  今晚吃什么  "}, headers=headers(session, "msg_ok"))

    assert response.status_code == 202, response.text
    data = response.json()["data"]
    assert data["state"] == "queued"
    # 本轮输入版本取家庭真实列（新家庭为 0），提交后由家庭写事务推进到 1
    assert data["input_version"] == 0
    assert data["thread_id"] == "thread_a"

    task = settled(client, data["task_id"])
    assert task["state"] == "succeeded"
    # 后台执行时任务已从 queued 推进到 running，终结后落到 succeeded。
    assert runtime.observed == ["running"]
    assert task["state"] == "succeeded"
    assert task["request_id"] == data["request_id"]
    # 任务结果与同步版一致：回复、领域、阶段、结果引用与审核状态原样给出
    assert task["result"] == {
        "reply": "今晚吃番茄炒蛋",
        "domain": "main",
        "stage": "planned",
        "result_ref": "prop_1",
        "review_status": "not_required",
        "missing_fields": [],
    }
    assert task["error"] is None
    assert household_input_version(database, identities["first"]) == 1

    # 云端只调用一次，入参绑定当前会话与当前家庭，作用域由适配器包装
    assert len(runtime.calls) == 1
    request, scope_household, scope_version = runtime.calls[0]
    assert (request.agent, request.route_id, request.thread_id) == (
        "main",
        "a3f18c02",
        "thread_a",
    )
    assert request.query == "今晚吃什么"
    assert request.task_id == data["task_id"]
    assert request.execution_not_after < request.reply_deadline_at
    assert scope_household == identities["first"]
    assert scope_version == data["input_version"]

    rows = stored(database)
    assert rows == [
        (0, "user", "第一条", None),
        (1, "assistant", "第二条", None),
        (2, "user", "今晚吃什么", data["task_id"]),
        (3, "assistant", "今晚吃番茄炒蛋", data["task_id"]),
    ]
    version, last_task_id, updated_at = conversation_state(database)
    assert (version, last_task_id) == (before[0] + 2, data["task_id"])
    assert updated_at > before[2]

    # 会话读取端点能读到本轮助手消息（页面轮询之外的常规读取路径）
    conversation = client.get("/api/v1/chat/conversations/main/a3f18c02").json()["data"]
    assert [item["role"] for item in conversation["messages"]][-2:] == ["user", "assistant"]
    assert conversation["messages"][-1]["content"] == "今晚吃番茄炒蛋"
    assert conversation["task_id"] == data["task_id"]


def test_needs_input_reports_missing_fields_without_proposal(logged_in, conversations, database):
    client, session = logged_in
    runtime = FakeRuntime(
        state="needs_input", reply="几个人吃？", missing=["servings"], result_ref="prop_ignored"
    )
    use_runtime(client, runtime)

    response = client.post(URL, json={"text": "做个晚饭"}, headers=headers(session, "msg_ask"))

    assert response.status_code == 202, response.text
    data = response.json()["data"]
    task = settled(client, data["task_id"])
    assert task["state"] == "waiting_user"
    assert task["result"]["missing_fields"] == ["servings"]
    # 结果引用原样透传，但提案载体（proposal）只在 succeeded 时生成。
    assert task["result"]["result_ref"] == "prop_ignored"
    assert data["proposal"] is None
    assert task["pending_reply_to_request_id"] == data["request_id"]
    assert stored(database)[-1][2] == "几个人吃？"
    assert len(stored(database)) == 4


def test_disabled_runtime_lands_contract_not_enabled_on_the_task(
    logged_in, conversations, database
):
    client, session = logged_in
    # 不覆盖依赖：走 lifespan 真实装配的 DisabledCloudRuntime
    assert isinstance(client.app.state.cloud_runtime, DisabledCloudRuntime)

    response = client.post(URL, json={"text": "今晚吃什么"}, headers=headers(session, "msg_off"))

    # 受理本身成功：云端未启用是任务失败原因，不再让发送请求 5xx。
    assert response.status_code == 202, response.text
    data = response.json()["data"]
    task = settled(client, data["task_id"])
    assert task["state"] == "failed"
    assert task["error"]["code"] == "CONTRACT_NOT_ENABLED"
    assert len(stored(database)) == 3
    assert conversation_state(database)[1] == data["task_id"]


def test_same_idempotency_key_replays_without_second_cloud_call(logged_in, conversations, database):
    client, session = logged_in
    runtime = FakeRuntime()
    use_runtime(client, runtime)

    first = client.post(URL, json={"text": "今晚吃什么"}, headers=headers(session, "msg_same"))
    assert first.status_code == 202, first.text
    receipt = first.json()["data"]
    assert settled(client, receipt["task_id"])["state"] == "succeeded"

    second = client.post(URL, json={"text": "今晚吃什么"}, headers=headers(session, "msg_same"))

    assert second.status_code == 202
    assert second.json()["data"] == receipt
    assert len(runtime.calls) == 1
    assert len(stored(database)) == 4

    changed = client.post(URL, json={"text": "换个说法"}, headers=headers(session, "msg_same"))
    assert changed.status_code == 409
    assert changed.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    assert len(runtime.calls) == 1


def test_replayed_request_reuses_the_task_and_runs_the_round_once(
    logged_in, conversations, database
):
    """同键重放返回同一 task_id，且只登记一次调用、只落一次回合消息。"""
    client, session = logged_in
    runtime = FakeRuntime()
    use_runtime(client, runtime)

    first = client.post(URL, json={"text": "今晚吃什么"}, headers=headers(session, "replay_key"))
    receipt = first.json()["data"]
    assert settled(client, receipt["task_id"])["state"] == "succeeded"

    replay = client.post(URL, json={"text": "今晚吃什么"}, headers=headers(session, "replay_key"))
    repeated = replay.json()["data"]

    assert (repeated["task_id"], repeated["request_id"]) == (
        receipt["task_id"],
        receipt["request_id"],
    )
    # 只执行一次：一次云端调用、一条任务、一次调用登记、一轮两条消息。
    assert len(runtime.calls) == 1
    with database() as db:
        assert len(list(db.scalars(select(Job)))) == 1
        assert len(list(db.scalars(select(JobInvocation)))) == 1
    assert [row[1] for row in stored(database)][-2:] == ["user", "assistant"]
    assert len(stored(database)) == 4
    # 重放不改写已终结的任务
    assert settled(client, receipt["task_id"])["state"] == "succeeded"


@pytest.mark.parametrize("text", ["", "   ", "长" * 4001])
def test_blank_or_oversized_text_is_rejected_before_any_cloud_call(
    logged_in, conversations, database, text
):
    client, session = logged_in
    runtime = FakeRuntime()
    use_runtime(client, runtime)

    response = client.post(
        URL, json={"text": text}, headers=headers(session, f"msg_bad_{len(text)}")
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
    assert runtime.calls == []
    assert len(stored(database)) == 2


def test_cloud_app_error_keeps_user_message_and_fails_task(logged_in, conversations, database):
    client, session = logged_in
    before = conversation_state(database)
    runtime = FakeRuntime(
        error=AppError(503, "UPSTREAM_TIMEOUT", "云端运行时响应超时", details={"entry": "R02"})
    )
    use_runtime(client, runtime)

    response = client.post(URL, json={"text": "今晚吃什么"}, headers=headers(session, "msg_err"))

    assert response.status_code == 202, response.text
    data = response.json()["data"]
    task = settled(client, data["task_id"])
    # 上游失败必须落为可见终态，不能留下轮询无法收敛的 retryable。
    assert task["state"] == "failed"
    assert task["error"] == {
        "code": "UPSTREAM_TIMEOUT",
        "message": "云端运行时响应超时",
        "details": {"entry": "R02"},
    }
    assert len(runtime.calls) == 1
    assert len(stored(database)) == 3
    assert [row[1] for row in stored(database)][-1:] == ["user"]
    version, last_task_id, updated_at = conversation_state(database)
    assert (version, last_task_id) == (before[0] + 1, data["task_id"])
    assert updated_at > before[2]


def test_new_route_starts_a_conversation_and_calls_the_cloud_once(logged_in):
    client, session = logged_in
    runtime = FakeRuntime()
    use_runtime(client, runtime)

    response = client.post(
        "/api/v1/chat/conversations/main/deadbeef/messages",
        json={"text": "今晚吃什么"},
        headers=headers(session, "msg_new_route"),
    )

    assert response.status_code == 202, response.text
    data = response.json()["data"]
    assert settled(client, data["task_id"])["state"] == "succeeded"
    assert len(runtime.calls) == 1
    # 补答只在指定等待回合时使用；新路由的首轮没有 reply_to_request_id
    assert runtime.calls[0][0].reply_to_request_id is None
