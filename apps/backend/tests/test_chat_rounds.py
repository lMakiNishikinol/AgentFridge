"""W08 逐轮受理、补答等待回合、幂等回执与 agent 回传。

发送端点按 W08 异步受理：POST 只回 202 排队回执，真实阶段从 ``/api/v1/tasks/{id}``
读，落库与回合状态直接查库断言。
"""

import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import anyio
import pytest
from fridge_bridge.runtime import EntryResponse, PlannerRequest
from sqlalchemy import func, select

from app.chat.models import ChatRound, Conversation, Message
from app.chat.service import (
    RoundContext,
    _accept_round,
    apply_runtime_result,
    lookup_invocation,
    run_round,
)
from app.core.errors import AppError
from app.core.mutations import apply_with_receipt, payload_digest
from app.core.security import Principal, new_id
from app.jobs.dependencies import get_cloud_runtime
from app.jobs.models import Job, JobInvocation
from app.sessions.models import Household
from tests.test_food_workspace import headers

pytestmark = pytest.mark.postgres

URL = "/api/v1/chat/conversations/main/a3f18c02/messages"
TASK_URL = "/api/v1/tasks/{}"
PENDING_STATES = {"queued", "running"}


class FakeRuntime:
    """云端替身：记录入参，可切换成功、补问与失败。"""

    def __init__(
        self, *, state="succeeded", reply="今晚吃番茄炒蛋", missing=(), error=None, on_plan=None
    ):
        self.state = state
        self.reply = reply
        self.missing = list(missing)
        self.error = error
        self.on_plan = on_plan
        self.calls: list[PlannerRequest] = []

    async def plan(self, request: PlannerRequest, **_scope) -> EntryResponse:
        self.calls.append(request)
        if self.on_plan is not None:
            self.on_plan(request)
        if self.error is not None:
            raise self.error
        return EntryResponse(
            request_id=request.request_id,
            task_id=request.task_id,
            invocation_id=request.invocation_id,
            state=self.state,
            reply=self.reply,
            result_ref=None,
            review_status="need_input" if self.state == "needs_input" else "not_required",
            missing_fields=self.missing,
            error=None,
            domain="main",
            stage="planned",
        )


@pytest.fixture
def conversation(database, identities):
    with database.begin() as db:
        db.add(
            Conversation(
                id="thread_rounds",
                household_id=identities["first"],
                agent="main",
                route_id="a3f18c02",
                title="回合",
            )
        )


def use_runtime(client, runtime):
    client.app.dependency_overrides[get_cloud_runtime] = lambda: runtime


def settled(client, task_id, timeout=10.0):
    """轮询任务读取端点直到终态；发送响应只有排队态。"""
    deadline = time.monotonic() + timeout
    while True:
        response = client.get(TASK_URL.format(task_id))
        assert response.status_code == 200, response.text
        task = response.json()["data"]
        if task["state"] not in PENDING_STATES:
            return task
        assert time.monotonic() < deadline, f"任务未在 {timeout}s 内进入终态：{task}"
        time.sleep(0.01)


def rows(database):
    with database() as db:
        return [
            (row.sequence, row.role, row.content, row.request_id)
            for row in db.scalars(
                select(Message)
                .where(Message.conversation_id == "thread_rounds")
                .order_by(Message.sequence)
            )
        ]


def input_version(database, household_id):
    with database() as db:
        return db.scalar(select(Household.input_version).where(Household.id == household_id))


def test_needs_input_registers_waiting_round_and_w09_points_to_it(
    logged_in, conversation, identities, database
):
    client, session = logged_in
    use_runtime(client, FakeRuntime(state="needs_input", reply="几个人吃？", missing=["servings"]))

    response = client.post(URL, json={"text": "做个晚饭"}, headers=headers(session, "round_ask"))

    assert response.status_code == 202, response.text
    data = response.json()["data"]
    assert data["state"] == "queued"
    task = settled(client, data["task_id"])
    assert task["state"] == "waiting_user"
    assert input_version(database, identities["first"]) == 1
    # 首轮 request_id 既是回合标识，也是任务的首轮标识。
    assert task["request_id"] == data["request_id"]
    assert task["pending_reply_to_request_id"] == data["request_id"]
    assert [row[1] for row in rows(database)] == ["user", "assistant"]


def test_reply_consumes_waiting_round_same_task_new_request(logged_in, conversation, database):
    client, session = logged_in
    use_runtime(client, FakeRuntime(state="needs_input", reply="几个人吃？", missing=["servings"]))
    first = client.post(URL, json={"text": "做个晚饭"}, headers=headers(session, "round_a")).json()[
        "data"
    ]
    assert settled(client, first["task_id"])["state"] == "waiting_user"

    runtime = FakeRuntime(reply="两人份番茄炒蛋")
    use_runtime(client, runtime)
    reply = client.post(
        URL,
        json={"text": "两个人", "reply_to_request_id": first["request_id"]},
        headers=headers(session, "round_b"),
    )
    assert reply.status_code == 202, reply.text
    data = reply.json()["data"]
    assert data["state"] == "queued"
    assert data["request_id"] != first["request_id"]
    assert data["task_id"] == first["task_id"]
    assert data["thread_id"] == first["thread_id"]
    assert data["input_version"] == first["input_version"] + 1
    assert settled(client, data["task_id"])["state"] == "succeeded"
    assert runtime.calls[0].reply_to_request_id == first["request_id"]
    assert [row[1] for row in rows(database)] == ["user", "assistant", "user", "assistant"]

    # 同一幂等键重放：不重复调用云端、不重复落库，回执与首次相同。
    replay = client.post(
        URL,
        json={"text": "两个人", "reply_to_request_id": first["request_id"]},
        headers=headers(session, "round_b"),
    )
    assert replay.json()["data"] == data
    assert len(runtime.calls) == 1
    assert len(rows(database)) == 4

    # 等待回合已被消费：再补答返回契约冲突码。
    again = client.post(
        URL,
        json={"text": "三个人", "reply_to_request_id": first["request_id"]},
        headers=headers(session, "round_c"),
    )
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "EXECUTION_CONFLICT"
    # 未知回合按不存在处理。
    missing = client.post(
        URL,
        json={"text": "两个人", "reply_to_request_id": "req_unknown"},
        headers=headers(session, "round_d"),
    )
    assert missing.status_code == 404


def test_new_request_supersedes_waiting_round(logged_in, conversation, database):
    client, session = logged_in
    use_runtime(client, FakeRuntime(state="needs_input", reply="几个人吃？", missing=["servings"]))
    first = client.post(URL, json={"text": "做个晚饭"}, headers=headers(session, "s1")).json()[
        "data"
    ]
    assert settled(client, first["task_id"])["state"] == "waiting_user"

    use_runtime(client, FakeRuntime(reply="换个话题"))
    changed = client.post(URL, json={"text": "冰箱里有什么"}, headers=headers(session, "s2"))
    assert changed.status_code == 202
    assert settled(client, changed.json()["data"]["task_id"])["state"] == "succeeded"
    with database() as db:
        assert db.get(ChatRound, first["request_id"]).state == "superseded"
    stale = client.post(
        URL,
        json={"text": "两个人", "reply_to_request_id": first["request_id"]},
        headers=headers(session, "s3"),
    )
    assert stale.status_code == 409


def test_cloud_failure_terminates_task_and_round_without_duplicate_messages(
    logged_in, conversation, database
):
    client, session = logged_in
    use_runtime(client, FakeRuntime(error=AppError(503, "UPSTREAM_TIMEOUT", "超时")))
    failed = client.post(URL, json={"text": "今晚吃什么"}, headers=headers(session, "retry_1"))
    assert failed.status_code == 202, failed.text
    accepted = failed.json()["data"]
    task = settled(client, accepted["task_id"])
    assert task["state"] == "failed"
    assert task["error"]["code"] == "UPSTREAM_TIMEOUT"
    assert [(row[1], row[2]) for row in rows(database)] == [("user", "今晚吃什么")]

    with database() as db:
        invocation = db.scalar(select(JobInvocation))
        assert invocation.state == "outcome_unknown"
        assert db.get(Job, invocation.task_id).state == "failed"
        assert db.get(ChatRound, invocation.request_id).state == "failed"
        assert db.scalar(select(func.count()).select_from(ChatRound)) == 1
        assert db.scalar(select(func.count()).select_from(Conversation)) == 1


def _claimed_round(database, identities):
    """直接走受理事务，得到一个仍在租约内的已登记调用。"""
    principal = Principal(
        user_id=identities["alice"],
        household_id=identities["first"],
        session_id="session_rounds",
        csrf_token="token",
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    request_id = new_id("req")
    invocation_id = new_id("inv")
    checkpoint_id = new_id("ckpt")
    digest = payload_digest({"text": "做个晚饭", "reply_to_request_id": None})
    with database() as db:
        ctx = RoundContext(
            conversation_id="thread_rounds",
            thread_id="thread_rounds",
            conversation_version=db.get(Conversation, "thread_rounds").version,
            waiting=None,
        )
    accepted = _accept_round(
        database,
        principal,
        ctx,
        request_id,
        new_id("task"),
        invocation_id,
        checkpoint_id,
        "做个晚饭",
        30.0,
        digest,
        f"identity-{request_id}",
    )
    return accepted


def _response(accepted, reply="番茄炒蛋"):
    return EntryResponse(
        request_id=accepted.request_id,
        task_id=accepted.task_id,
        invocation_id=accepted.invocation_id,
        state="succeeded",
        reply=reply,
        result_ref=None,
        review_status="not_required",
        missing_fields=[],
        error=None,
        domain="main",
        stage="planned",
    )


def test_chat_execution_deadline_terminates_the_task_and_round(database, identities, conversation):
    accepted = _claimed_round(database, identities)
    accepted = replace(accepted, execution_not_after=datetime.now(UTC) + timedelta(seconds=0.1))

    class SlowRuntime:
        async def plan(self, *_args, **_kwargs):
            await anyio.sleep(5)

    anyio.run(
        run_round,
        database,
        identities["first"],
        SlowRuntime(),
        accepted,
        "a3f18c02",
    )

    with database() as db:
        task = db.get(Job, accepted.task_id)
        round_ = db.get(ChatRound, accepted.request_id)
        assert (task.state, task.error["code"]) == ("failed", "UPSTREAM_TIMEOUT")
        assert task.lease_until is None
        assert round_.state == "failed"
        assert db.get(JobInvocation, accepted.invocation_id).state == "outcome_unknown"
    assert [(row[1], row[2]) for row in rows(database)] == [("user", "做个晚饭")]


def test_task_read_expires_stale_running_chat_round(logged_in, conversation, identities, database):
    client, _ = logged_in
    accepted = _claimed_round(database, identities)
    expired = datetime.now(UTC) - timedelta(hours=2)
    with database.begin() as db:
        task = db.get(Job, accepted.task_id)
        task.state = "running"
        task.lease_until = None  # legacy worker never persisted this lease
        invocation = db.get(JobInvocation, accepted.invocation_id)
        invocation.lease_until = expired

    response = client.get(TASK_URL.format(accepted.task_id))

    assert response.status_code == 200, response.text
    assert response.json()["data"]["state"] == "failed"
    assert response.json()["data"]["error"]["code"] == "WORKER_LEASE_EXPIRED"
    with database() as db:
        assert db.get(Job, accepted.task_id).state == "failed"
        assert db.get(ChatRound, accepted.request_id).state == "failed"
        assert db.get(JobInvocation, accepted.invocation_id).state == "outcome_unknown"
    assert [(row[1], row[2]) for row in rows(database)] == [("user", "做个晚饭")]


def test_household_input_conflict_refreshes_once_on_same_invocation(
    logged_in, conversation, database, identities
):
    client, session = logged_in
    mutated = False

    def change_input(_request):
        nonlocal mutated
        if not mutated:
            mutated = True
            with database.begin() as db:
                db.get(Household, identities["first"]).input_version += 1

    runtime = FakeRuntime(on_plan=change_input)
    use_runtime(client, runtime)
    response = client.post(
        URL, json={"text": "今晚吃什么"}, headers=headers(session, "conflict_once")
    )
    assert response.status_code == 202, response.text
    receipt = response.json()["data"]
    task = settled(client, receipt["task_id"])
    assert task["state"] == "succeeded"
    assert len(runtime.calls) == 2
    assert runtime.calls[0].request_id == runtime.calls[1].request_id == receipt["request_id"]
    assert runtime.calls[0].task_id == runtime.calls[1].task_id == receipt["task_id"]
    assert runtime.calls[0].invocation_id == runtime.calls[1].invocation_id
    assert runtime.calls[0].checkpoint_id == runtime.calls[1].checkpoint_id
    with database() as db:
        invocation = db.scalar(select(JobInvocation))
        round_ = db.get(ChatRound, receipt["request_id"])
        assert invocation.execution_generation == 2
        current_version = db.get(Household, identities["first"]).input_version
        assert invocation.input_version == current_version
        assert round_.input_version == invocation.input_version
        assert db.scalar(select(func.count()).select_from(ChatRound)) == 1
        assert db.scalar(select(func.count()).select_from(Conversation)) == 1
    assert [item[1] for item in rows(database)] == ["user", "assistant"]


def test_runtime_result_writeback_applies_once_and_conflicts(database, identities, conversation):
    accepted = _claimed_round(database, identities)
    assert lookup_invocation(database, accepted.invocation_id) == {"state": "in_flight"}

    applied = apply_runtime_result(
        database, accepted.lease_generation, accepted.input_version, _response(accepted)
    )
    assert applied.state == "succeeded"
    assert applied.task_id == accepted.task_id
    assert len(rows(database)) == 2
    assert lookup_invocation(database, accepted.invocation_id)["state"] == "applied"

    # 同一回执重放读原结果，不重复写入。
    assert (
        apply_runtime_result(
            database, accepted.lease_generation, accepted.input_version, _response(accepted)
        )
        == applied
    )
    assert len(rows(database)) == 2

    # 同一调用登记不同结果：冲突，不能覆盖已应用结果。
    with pytest.raises(AppError) as conflict:
        apply_runtime_result(
            database,
            accepted.lease_generation,
            accepted.input_version,
            _response(accepted, "换一道"),
        )
    assert conflict.value.code == "RESULT_CONFLICT"


def test_runtime_result_rejects_stale_generation(database, identities, conversation):
    accepted = _claimed_round(database, identities)
    with pytest.raises(AppError) as stale:
        apply_runtime_result(
            database, accepted.lease_generation + 1, accepted.input_version, _response(accepted)
        )
    assert stale.value.code == "EXECUTION_CONFLICT"
    assert [(row[1], row[2]) for row in rows(database)] == [("user", "做个晚饭")]


def test_apply_with_receipt_advances_real_input_version(database, identities, conversation):
    _claimed_round(database, identities)
    before = input_version(database, identities["first"])

    def handler(db, home):
        return {"ok": True}

    assert apply_with_receipt(database, identities["first"], "op_bump", "digest", handler) == {
        "ok": True
    }
    assert input_version(database, identities["first"]) == before + 1
