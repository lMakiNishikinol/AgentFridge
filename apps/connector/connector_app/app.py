"""connector 主循环：B01 领取 → 固定分派表执行本地 T 服务 → B06 回执。

设计要点：
* 领取用长轮询；执行期间后台线程按 ``renew_seconds`` 续租。
* 调用本地业务前先写 operation 日志，重启后按日志继续，不重复执行已确认写入。
* 写工具结果未知时先按原 ``operation_id`` 对账，确认未执行才按原标识重试。
* 网络失败保留记录并指数退避；relay 明确拒绝的终态回执转人工对账。
"""

import logging
import threading
import time
import uuid
from contextlib import nullcontext
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Self

from fridge_bridge.contracts import BusinessResult, Delivery, ResultSubmission, digest

from connector_app import business as business_states
from connector_app.business import BusinessClient
from connector_app.config import Settings
from connector_app.dispatch import CAPABILITIES, DispatchError, ToolRoute, route_for
from connector_app.journal import Journal, Row, utc_now
from connector_app.relay import RelayClient, RelayRefused, RelayUnavailable

logger = logging.getLogger("agentfridge.connector")


class Outcome(StrEnum):
    """一轮处理的结果，供日志与测试断言。"""

    IDLE = "idle"
    DONE = "done"
    DUPLICATE = "duplicate"
    RETRY_SCHEDULED = "retry_scheduled"
    LEASE_EXPIRED = "lease_expired"
    TOOL_REJECTED = "tool_rejected"
    PAYLOAD_CONFLICT = "payload_conflict"
    ABANDONED = "abandoned"


def receipt_for(execution_id: str) -> str:
    """回执 ID 由 execution_id 稳定派生：重投沿用同一 ID，relay 才能幂等去重。"""
    return "rcpt_" + digest(["receipt", execution_id])[:40]


class LeaseKeeper:
    """执行期间的租约续租线程。

    租约被 relay 判为失效时记录 ``lost`` 并停止续租，但不打断已在进行的本地调用；
    随后的回执由 relay 记入对账模式。
    """

    def __init__(self, relay: RelayClient, delivery: Delivery, interval: float):
        self._relay = relay
        self._delivery = delivery
        self._interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.lost = False
        self.last_error: str | None = None

    def renew_once(self) -> bool:
        """续租一次；返回是否仍可继续续租。"""
        try:
            self._relay.renew(self._delivery)
            return True
        except RelayRefused as exc:
            self.lost = True
            self.last_error = exc.code
            logger.warning("续租被拒绝，租约已丢失 code=%s", exc.code)
            return False
        except RelayUnavailable as exc:
            self.last_error = str(exc)
            return True

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="connector-lease", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=self._interval + 1)

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                if not self.renew_once():
                    return
            except Exception:
                if self._stop.is_set():
                    return
                logger.exception("续租线程异常退出")

    def __enter__(self) -> Self:
        self.start()
        return self

    def __exit__(self, *_exc) -> None:
        self.stop()


class Connector:
    def __init__(
        self,
        settings: Settings,
        relay: RelayClient,
        business: BusinessClient,
        journal: Journal,
        *,
        now=utc_now,
        sleep=time.sleep,
    ):
        self.settings = settings
        self.relay = relay
        self.business = business
        self.journal = journal
        self._now = now
        self._sleep = sleep
        self._stop = threading.Event()
        self._heartbeat_thread: threading.Thread | None = None
        self.backend_ready = True

    # ---- 生命周期 ----

    @property
    def stopping(self) -> bool:
        return self._stop.is_set()

    def request_shutdown(self) -> None:
        """优雅退出：置停止位并关闭客户端，中断阻塞中的长轮询。"""
        if self._stop.is_set():
            return
        self._stop.set()
        self.relay.close()
        self.business.close()

    def close(self) -> None:
        self._stop.set()
        self.journal.close()

    def run(self) -> None:
        logger.info(
            "connector 启动 consumer_id=%s relay=%s business=%s",
            self.settings.consumer_id,
            self.settings.relay_url,
            self.settings.business_url,
        )
        self.check_backend()
        self.heartbeat_once()
        self._heartbeat_thread = threading.Thread(
            target=self._heartbeat_loop, name="connector-heartbeat", daemon=True
        )
        self._heartbeat_thread.start()
        try:
            while not self.stopping:
                try:
                    outcome = self.run_once()
                except Exception:
                    if self.stopping:
                        break
                    raise
                if outcome in {Outcome.RETRY_SCHEDULED, Outcome.LEASE_EXPIRED, Outcome.IDLE}:
                    self._sleep(
                        min(self.settings.retry_base_seconds, self.settings.retry_max_seconds)
                    )
        finally:
            self._stop.set()
            if self._heartbeat_thread is not None:
                self._heartbeat_thread.join(timeout=self.settings.heartbeat_seconds + 1)
            logger.info("connector 已停止")

    # ---- 心跳 ----

    def check_backend(self) -> bool:
        self.backend_ready = self.business.healthy(self.settings.business_health_path)
        if not self.backend_ready:
            logger.warning("本地业务健康检查未通过，心跳上报 backend_ready=false")
        return self.backend_ready

    def heartbeat_once(self) -> bool:
        try:
            data = self.relay.heartbeat(
                consumer_id=self.settings.consumer_id,
                capabilities=CAPABILITIES,
                backend_ready=self.backend_ready,
                pending_results=self.journal.pending_count(),
            )
        except (RelayUnavailable, RelayRefused) as exc:
            logger.warning("心跳暂未送达：%s", exc)
            return False
        return bool(data.get("accepted"))

    def _heartbeat_loop(self) -> None:
        while not self._stop.wait(self.settings.heartbeat_seconds):
            try:
                self.check_backend()
                self.heartbeat_once()
            except Exception:
                if self._stop.is_set():
                    return
                logger.exception("心跳线程异常")

    # ---- 一轮处理 ----

    def run_once(self) -> Outcome:
        """先续做本地未完成的记录，再领取一条新命令。"""
        if self.stopping:
            return Outcome.IDLE
        resumed = self.resume()
        if resumed is not None:
            return resumed
        delivery = self._claim()
        if delivery is None:
            return Outcome.IDLE
        return self.handle(delivery)

    def resume(self) -> Outcome | None:
        """处理一条到期未完成的日志记录（重启恢复／退避到期）。"""
        due = self.journal.due(self._now())
        return self._process(due[0]) if due else None

    def _process(self, row: Row) -> Outcome:
        now = self._now()
        if now.timestamp() > row.deadline_at:
            self.journal.mark_abandoned(row.execution_id, reason="RECONCILE_WINDOW_ENDED", now=now)
            logger.error("超出对账窗口，转人工核对 execution_id=%s", row.execution_id)
            return Outcome.ABANDONED
        if row.business_result is not None:
            return self._submit(row)
        try:
            route = route_for(row.tool)
        except DispatchError:
            self.journal.mark_rejected(row.execution_id, code="TOOL_NOT_DISPATCHABLE", now=now)
            logger.error("工具不在固定分派表：%s", row.tool)
            return Outcome.TOOL_REJECTED
        if route.write:
            return self._reconcile(row, route)
        return self._execute(row, route)

    # ---- 投递 ----

    def _claim(self) -> Delivery | None:
        """长轮询领取；网络失败时沿用同一 claim_id 重试，避免生成两条领取记录。"""
        claim_id = uuid.uuid4().hex
        attempts = self.settings.claim_attempts
        for attempt in range(1, attempts + 1):
            try:
                return self.relay.claim(
                    claim_id,
                    self.settings.consumer_id,
                    self.settings.poll_wait_seconds,
                    self.settings.claim_timeout_seconds,
                )
            except RelayUnavailable as exc:
                if attempt == attempts:
                    logger.warning("领取失败，本轮跳过：%s", exc)
                    return None
                self._sleep(self._backoff(attempt - 1))
            except RelayRefused as exc:
                logger.error("relay 拒绝领取（HTTP %s %s）", exc.status, exc.code)
                return None
        return None

    def handle(self, delivery: Delivery) -> Outcome:
        now = self._now()
        row = self.journal.get(delivery.execution_id)
        if row is not None and row.payload_hash != delivery.payload_hash:
            self.journal.mark_rejected(delivery.execution_id, code="PAYLOAD_HASH_CONFLICT", now=now)
            logger.error("执行标识内容冲突，拒绝执行 execution_id=%s", delivery.execution_id)
            return Outcome.PAYLOAD_CONFLICT
        if row is not None and row.status == "submitted":
            logger.info("该执行已回执完成，不重复执行 execution_id=%s", delivery.execution_id)
            return Outcome.DUPLICATE
        row, fresh = self.journal.record(
            delivery, now, deadline_at=now.timestamp() + self.settings.reconcile_seconds
        )
        if now >= delivery.lease_until or now >= delivery.execution_not_after:
            self.journal.mark_stale(delivery.execution_id, reason="LEASE_EXPIRED", now=now)
            logger.warning(
                "投递租约在本地执行前已失效，等 relay 重新投递 execution_id=%s",
                delivery.execution_id,
            )
            return Outcome.LEASE_EXPIRED
        try:
            route = route_for(delivery.tool)
        except DispatchError:
            self.journal.mark_rejected(delivery.execution_id, code="TOOL_NOT_DISPATCHABLE", now=now)
            logger.error("工具不在固定分派表：%s", delivery.tool)
            return Outcome.TOOL_REJECTED
        if row.business_result is not None:
            return self._submit(row)
        if route.write and not fresh:
            # 恢复出来的写工具：旧投递可能已执行，先按原标识对账
            return self._reconcile(row, route)
        return self._execute(row, route, delivery)

    # ---- 执行／对账／回执 ----

    def _execute(self, row: Row, route: ToolRoute, delivery: Delivery | None = None) -> Outcome:
        if self._now() >= datetime.fromisoformat(row.execution_not_after):
            # relay 的执行期限已过（例如重启拖过了窗口）：不再写本地业务
            self.journal.mark_abandoned(
                row.execution_id, reason="EXECUTION_DEADLINE_PASSED", now=self._now()
            )
            logger.error("超过执行期限，未调用本地业务 execution_id=%s", row.execution_id)
            return Outcome.ABANDONED
        keeper = (
            LeaseKeeper(self.relay, delivery, self.settings.renew_seconds)
            if delivery is not None
            else None
        )
        try:
            with keeper if keeper is not None else nullcontext():
                outcome = self.business.execute(
                    route,
                    execution_id=row.execution_id,
                    operation_id=row.operation_id,
                    request_id=row.request_id,
                    context_id=row.context_id,
                    arguments=row.arguments,
                )
        except Exception as exc:  # 本地调用异常一律按结果未知处理，保留日志
            logger.exception("本地工具调用异常 execution_id=%s", row.execution_id)
            return self._schedule_retry(row, f"LOCAL:{type(exc).__name__}")
        now = self._now()
        if keeper is not None and keeper.lost:
            logger.warning("租约丢失，回执将记入 relay 对账模式 execution_id=%s", row.execution_id)
        if outcome.state in {business_states.OK, business_states.ERROR}:
            row = self.journal.mark_executed(
                row.execution_id,
                result=outcome.result.model_dump(mode="json"),
                receipt_id=receipt_for(row.execution_id),
                completed_at=now,
                now=now,
            )
            return self._submit(row)
        return self._schedule_retry(row, outcome.detail)

    def _reconcile(self, row: Row, route: ToolRoute) -> Outcome:
        if row.operation_id is None:
            self.journal.mark_abandoned(
                row.execution_id, reason="WRITE_WITHOUT_OPERATION_ID", now=self._now()
            )
            logger.error("写工具缺少 operation_id，无法对账 execution_id=%s", row.execution_id)
            return Outcome.ABANDONED
        outcome = self.business.lookup(
            route,
            execution_id=row.execution_id,
            operation_id=row.operation_id,
            request_id=row.request_id,
            context_id=row.context_id,
            arguments=row.arguments,
        )
        now = self._now()
        if outcome.state == business_states.COMMITTED and outcome.result is not None:
            row = self.journal.mark_executed(
                row.execution_id,
                result=outcome.result.model_dump(mode="json"),
                receipt_id=receipt_for(row.execution_id),
                completed_at=now,
                now=now,
            )
            logger.info("按 operation_id 取回已提交结果 execution_id=%s", row.execution_id)
            return self._submit(row)
        if outcome.state == business_states.NOT_STARTED:
            logger.info("本地确认未执行，按原 operation_id 重试 execution_id=%s", row.execution_id)
            return self._execute(row, route)
        return self._schedule_retry(row, f"RECONCILE:{outcome.detail}")

    def _submit(self, row: Row) -> Outcome:
        if row.business_result is None or row.receipt_id is None or row.completed_at is None:
            raise ValueError(f"回执缺少已保存的业务结果：{row.execution_id}")
        submission = ResultSubmission(
            execution_id=row.execution_id,
            delivery_attempt=row.attempt,
            lease_token=row.lease_token,
            payload_hash=row.payload_hash,
            receipt_id=row.receipt_id,
            completed_at=datetime.fromisoformat(row.completed_at),
            result_hash=digest(row.business_result),
            business_result=BusinessResult.model_validate(row.business_result),
        )
        try:
            data = self.relay.submit(row.command_id, submission)
        except RelayUnavailable as exc:
            return self._schedule_retry(row, f"SUBMIT:{exc}")
        except RelayRefused as exc:
            now = self._now()
            if exc.code == "CLOCK_SKEW":
                # 本地与 relay 时钟偏差：改用 relay 自报的 accepted_at 重投，不写终态失败
                self.journal.set_completed_at(
                    row.execution_id,
                    completed_at=datetime.fromisoformat(row.accepted_at),
                    now=now,
                )
                logger.warning(
                    "回执完成时间超出 relay 时钟窗口，已改用 accepted_at execution_id=%s",
                    row.execution_id,
                )
                return self._schedule_retry(row, f"RELAY:{exc.code}")
            if exc.status in {403, 409, 410, 422}:
                self.journal.mark_abandoned(row.execution_id, reason=f"RELAY:{exc.code}", now=now)
                logger.error(
                    "relay 拒绝该回执，转人工核对 execution_id=%s code=%s",
                    row.execution_id,
                    exc.code,
                )
                return Outcome.ABANDONED
            return self._schedule_retry(row, f"RELAY:{exc.code}")
        mode = str(data.get("mode") or "")
        self.journal.mark_submitted(row.execution_id, mode=mode, now=self._now())
        logger.info("回执已确认 execution_id=%s mode=%s", row.execution_id, mode or "active")
        return Outcome.DONE

    def _schedule_retry(self, row: Row, detail: str) -> Outcome:
        now = self._now()
        next_attempt = now + timedelta(seconds=self._backoff(row.attempts))
        self.journal.mark_unknown(
            row.execution_id, error=detail, next_attempt_at=next_attempt, now=now
        )
        logger.warning(
            "保留记录并退避重试 execution_id=%s detail=%s next=%s",
            row.execution_id,
            detail,
            next_attempt.isoformat(timespec="seconds"),
        )
        return Outcome.RETRY_SCHEDULED

    def _backoff(self, attempts: int) -> float:
        delay = self.settings.retry_base_seconds * 2 ** min(attempts, 6)
        return min(delay, self.settings.retry_max_seconds)
