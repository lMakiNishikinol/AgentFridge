"""运行循环与优雅退出（真实线程，短超时）。"""

import threading
import time

from conftest import make_delivery

from connector_app.app import Outcome


def test_run_loop_processes_command_and_stops_gracefully(harness):
    """后台心跳 + 长轮询循环在收到退出请求后干净结束。"""
    h = harness(
        [make_delivery()],
        sleep=time.sleep,
        poll_wait_seconds=1,
        renew_seconds=0.5,
        heartbeat_seconds=0.2,
        retry_base_seconds=0.2,
    )
    submitted = threading.Event()
    h.relay.on_result = submitted.set

    worker = threading.Thread(target=h.connector.run, name="connector-run", daemon=True)
    worker.start()
    assert submitted.wait(5), "一轮领取→执行→回执未在超时内完成"

    h.connector.request_shutdown()
    worker.join(5)
    assert not worker.is_alive(), "退出请求后主循环仍在运行"
    assert h.connector.stopping is True

    assert h.journal.get("exec_1").status == "submitted"
    assert len(h.business.executions) == 1
    assert h.relay.heartbeats, "心跳线程未上报"
    assert h.relay.heartbeats[0]["consumer_id"] == "connector_1"


def test_shutdown_before_start_does_not_execute(harness):
    """退出请求先于启动时，不再领取命令。"""
    h = harness([make_delivery()])
    h.connector.request_shutdown()
    assert h.connector.run_once() is Outcome.IDLE
    assert h.relay.claim_calls == []
    assert h.business.executions == []
