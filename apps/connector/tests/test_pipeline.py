"""①领取→执行→回执、③回执重投幂等、④未知写入对账。"""

from datetime import datetime, timedelta

from conftest import CONTEXT_DATA, NOW, REVIEW_ARGS, REVIEW_RESULT, make_delivery, write_delivery
from fridge_bridge.contracts import Delivery, digest

from connector_app import app as app_module
from connector_app.app import Outcome, receipt_for
from connector_app.dispatch import DispatchError


def test_claim_execute_and_submit_receipt(harness):
    """① 领取投递、按分派表调用本地 T01、用 relay 给的上报标识回执。"""
    h = harness([make_delivery()])
    assert h.connector.run_once() is Outcome.DONE

    assert len(h.relay.claim_calls) == 1
    claim = h.relay.claim_calls[0]
    assert claim["consumer_id"] == "connector_1"
    assert claim["wait_seconds"] == 5
    assert claim["max_items"] == 1

    assert h.business.executions == [
        {
            "path": "/v1/tools/fridge_context",
            "tool": "fridge_context",
            "json": {
                "execution_id": "exec_1",
                "operation_id": None,
                "request_id": "req_1",
                "context_id": "ctx_1",
                "tool": "fridge_context",
                "business": {},
            },
        }
    ]

    assert len(h.relay.result_calls) == 1
    receipt = h.relay.result_calls[0]
    assert receipt["execution_id"] == "exec_1"
    assert receipt["payload_hash"] == "a" * 64
    assert receipt["delivery_attempt"] == 1
    assert receipt["lease_token"] == "t" * 40
    assert receipt["receipt_id"] == receipt_for("exec_1")
    assert receipt["business_result"] == {
        "ok": True,
        "request_id": "req_1",
        "data": CONTEXT_DATA,
        "error": None,
    }
    assert receipt["result_hash"] == digest(receipt["business_result"])
    assert h.journal.get("exec_1").status == "submitted"


def test_write_tool_uses_local_operation_id_and_execution_id(harness):
    """写工具的 operation_id 只用于本地幂等与对账，回执本身按 execution_id 关联。"""
    h = harness([write_delivery()])
    assert h.connector.run_once() is Outcome.DONE

    execution = h.business.executions[0]["json"]
    assert execution["operation_id"] == "op_1"
    assert execution["business"] == REVIEW_ARGS

    receipt = h.relay.result_calls[0]
    assert receipt["execution_id"] == "exec_1"
    assert receipt["payload_hash"] == "b" * 64
    assert "operation_id" not in receipt
    assert receipt["business_result"]["data"] == REVIEW_RESULT
    assert h.journal.get("exec_1").receipt_id == receipt["receipt_id"]


def test_receipt_replay_after_restart_is_idempotent(harness):
    """③ 回执未送达后重启：只重投同一回执，不重复执行已完成的写入。"""
    h = harness([make_delivery()])
    h.relay.result_failures = 1
    assert h.connector.run_once() is Outcome.RETRY_SCHEDULED

    row = h.journal.get("exec_1")
    assert row.status == "unknown"
    assert row.receipt_id == receipt_for("exec_1")
    assert len(h.business.executions) == 1
    first = h.relay.result_calls[0]

    h.restart()
    h.clock.advance(1)
    assert h.connector.run_once() is Outcome.DONE

    assert len(h.business.executions) == 1  # 已确认的写入不再执行
    assert len(h.relay.result_calls) == 2
    second = h.relay.result_calls[1]
    assert second["receipt_id"] == first["receipt_id"]
    assert second["result_hash"] == first["result_hash"]
    assert second["completed_at"] == first["completed_at"]
    assert h.journal.get("exec_1").status == "submitted"

    # 终态记录不再触发领取或回执
    assert h.connector.run_once() is Outcome.IDLE
    assert len(h.business.executions) == 1
    assert len(h.relay.result_calls) == 2


def test_unknown_write_is_reconciled_by_operation_id(harness):
    """④ 本地调用结果未知：不臆造回执，恢复后按原 operation_id 取回结果。"""
    h = harness([write_delivery()])
    h.business.fail_execute = "network"
    assert h.connector.run_once() is Outcome.RETRY_SCHEDULED

    row = h.journal.get("exec_1")
    assert row.status == "unknown"
    assert row.attempts == 1
    assert row.last_error.startswith("TRANSPORT")
    assert h.relay.result_calls == []

    h.business.fail_execute = None
    h.business.lookup_state = "committed"
    h.business.committed["op_1"] = REVIEW_RESULT
    h.clock.advance(1)
    assert h.connector.run_once() is Outcome.DONE

    assert h.business.lookups == [
        {
            "operation_id": "op_1",
            "params": {"tool": "fridge_review_record", "execution_id": "exec_1"},
        }
    ]
    assert len(h.business.executions) == 1  # 没有重做写入
    receipt = h.relay.result_calls[0]
    assert receipt["business_result"]["data"] == REVIEW_RESULT
    assert receipt["payload_hash"] == "b" * 64
    assert h.journal.get("exec_1").status == "submitted"


def test_unknown_write_retried_only_after_confirmed_not_started(harness):
    """④ 本地确认未执行后，才按原 execution_id／operation_id 重试。"""
    h = harness([write_delivery()])
    h.business.fail_execute = "network"
    assert h.connector.run_once() is Outcome.RETRY_SCHEDULED

    h.business.fail_execute = None
    h.clock.advance(1)
    assert h.connector.run_once() is Outcome.DONE

    assert h.business.lookups[0]["operation_id"] == "op_1"
    assert len(h.business.executions) == 2
    assert h.business.executions[0]["json"]["execution_id"] == "exec_1"
    assert h.business.executions[1]["json"]["execution_id"] == "exec_1"
    assert h.business.executions[1]["json"]["operation_id"] == "op_1"
    assert len(h.relay.result_calls) == 1


def test_tool_outside_dispatch_table_is_rejected(harness, monkeypatch):
    """⑤ 分派表之外的工具不执行、不回执，只留拒绝记录。"""

    def refuse(tool):
        raise DispatchError(f"未登记：{tool}")

    h = harness([make_delivery()])
    monkeypatch.setattr(app_module, "route_for", refuse)
    assert h.connector.run_once() is Outcome.TOOL_REJECTED

    assert h.business.executions == []
    assert h.relay.result_calls == []
    row = h.journal.get("exec_1")
    assert row.status == "rejected"
    assert row.last_error == "TOOL_NOT_DISPATCHABLE"


def test_contract_violating_local_result_is_not_submitted(harness):
    """本地返回不符契约时保持未知，不把错误结果写成 relay 终态。"""
    h = harness([make_delivery()])
    h.business.override = dict(CONTEXT_DATA, context_id="ctx_other")
    assert h.connector.run_once() is Outcome.RETRY_SCHEDULED

    assert h.relay.result_calls == []
    row = h.journal.get("exec_1")
    assert row.status == "unknown"
    assert row.last_error.startswith("CONTRACT:")


def test_payload_hash_conflict_is_rejected(harness):
    """同一 execution_id 的内容变更必须拒绝，避免把别的写入结果回执上去。"""
    h = harness()
    h.journal.record(
        Delivery.model_validate(make_delivery()), NOW, deadline_at=NOW.timestamp() + 600
    )
    conflicting = Delivery.model_validate(make_delivery(payload_hash="d" * 64))
    assert h.connector.handle(conflicting) is Outcome.PAYLOAD_CONFLICT

    assert h.business.executions == []
    assert h.relay.result_calls == []
    row = h.journal.get("exec_1")
    assert row.status == "rejected"
    assert row.last_error == "PAYLOAD_HASH_CONFLICT"


def test_execution_after_deadline_is_abandoned_on_resume(harness):
    """重启后执行期限已过：不再调用本地业务，记终态待人工核对。"""
    h = harness()
    stale = make_delivery(execution_not_after=(NOW + timedelta(seconds=5)).isoformat())
    h.journal.record(Delivery.model_validate(stale), NOW, deadline_at=NOW.timestamp() + 600)

    h.clock.advance(10)
    assert h.connector.run_once() is Outcome.ABANDONED
    assert h.business.executions == []
    row = h.journal.get("exec_1")
    assert row.status == "abandoned"
    assert row.last_error == "EXECUTION_DEADLINE_PASSED"


def test_idle_when_relay_has_no_command(harness):
    h = harness()
    assert h.connector.run_once() is Outcome.IDLE
    assert h.business.executions == []
    assert len(h.relay.claim_calls) == 1


def test_clock_skew_repairs_completed_at_and_resubmits(harness):
    """完成时间超出 relay 时钟窗口时改用 accepted_at 重投，不写终态失败。"""
    accepted_at = NOW - timedelta(seconds=30)
    h = harness([make_delivery(accepted_at=accepted_at.isoformat())])
    h.relay.result_refusals = [(422, "CLOCK_SKEW")]
    assert h.connector.run_once() is Outcome.RETRY_SCHEDULED

    h.clock.advance(1)
    assert h.connector.run_once() is Outcome.DONE
    first, second = h.relay.result_calls
    first_completed = datetime.fromisoformat(first["completed_at"])
    second_completed = datetime.fromisoformat(second["completed_at"])
    assert first_completed == NOW
    assert second_completed == accepted_at  # 改用 relay 自报的 accepted_at
    assert second["receipt_id"] == first["receipt_id"]
    assert second["result_hash"] == first["result_hash"]
    assert h.journal.get("exec_1").status == "submitted"


def test_terminal_receipt_refusal_is_abandoned_not_retried(harness):
    """relay 判定回执内容冲突时停止重投，留待人工核对。"""
    h = harness([make_delivery()])
    h.relay.result_refusals = [(409, "RESULT_CONFLICT")]
    assert h.connector.run_once() is Outcome.ABANDONED

    row = h.journal.get("exec_1")
    assert row.status == "abandoned"
    assert row.last_error == "RELAY:RESULT_CONFLICT"
    assert len(h.relay.result_calls) == 1
    assert len(h.business.executions) == 1
