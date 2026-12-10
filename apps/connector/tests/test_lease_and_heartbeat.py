"""②租约过期与心跳。"""

from datetime import timedelta

from conftest import NOW, make_delivery
from fridge_bridge.contracts import Delivery

from connector_app.app import LeaseKeeper, Outcome
from connector_app.dispatch import CAPABILITIES


def test_delivery_with_expired_lease_is_not_executed(harness):
    """② 投递租约在执行前已失效：不执行、不回执，等 relay 以新租约重投。"""
    expired = make_delivery(lease_until=(NOW - timedelta(seconds=1)).isoformat())
    h = harness([expired])
    assert h.connector.run_once() is Outcome.LEASE_EXPIRED

    assert h.business.executions == []
    assert h.relay.result_calls == []
    row = h.journal.get("exec_1")
    assert row.status == "stale"
    assert row.last_error == "LEASE_EXPIRED"


def test_delivery_after_execution_deadline_is_not_executed(harness):
    """超过 execution_not_after 的投递同样不执行。"""
    late = make_delivery(
        execution_not_after=(NOW - timedelta(seconds=1)).isoformat(),
    )
    h = harness([late])
    assert h.connector.run_once() is Outcome.LEASE_EXPIRED
    assert h.business.executions == []
    assert h.journal.get("exec_1").status == "stale"


def test_lease_keeper_keeps_renewing_while_lease_is_valid(harness):
    h = harness()
    delivery = Delivery.model_validate(make_delivery())
    keeper = LeaseKeeper(h.connector.relay, delivery, 60)
    assert keeper.renew_once() is True
    assert keeper.lost is False
    assert h.relay.renew_calls[0]["execution_id"] == "exec_1"
    assert h.relay.renew_calls[0]["delivery_attempt"] == 1
    assert h.relay.renew_calls[0]["lease_token"] == "t" * 40


def test_lease_keeper_marks_lost_when_renew_is_refused(harness):
    """② relay 判定租约失效后停止续租，且不因此重复执行本地工具。"""
    h = harness()
    h.relay.renew_refused = True
    delivery = Delivery.model_validate(make_delivery())
    keeper = LeaseKeeper(h.connector.relay, delivery, 60)

    assert keeper.renew_once() is False
    assert keeper.lost is True
    assert keeper.last_error == "LEASE_EXPIRED"
    assert len(h.relay.renew_calls) == 1
    assert h.business.executions == []


def test_heartbeat_reports_capabilities_and_pending(harness):
    h = harness([make_delivery()])
    h.relay.result_failures = 1
    assert h.connector.run_once() is Outcome.RETRY_SCHEDULED

    assert h.connector.check_backend() is True
    assert h.connector.heartbeat_once() is True
    beat = h.relay.heartbeats[-1]
    assert beat["consumer_id"] == "connector_1"
    assert beat["capabilities"] == sorted(CAPABILITIES)
    assert beat["backend_ready"] is True
    assert beat["pending_results"] == 1
    assert beat["bridge_protocol"] == "0.1"


def test_unhealthy_backend_is_reported_in_heartbeat(harness):
    h = harness([make_delivery()])
    h.business.healthy = False
    assert h.connector.check_backend() is False
    assert h.connector.heartbeat_once() is True
    assert h.relay.heartbeats[-1]["backend_ready"] is False
    assert h.business.executions == []
