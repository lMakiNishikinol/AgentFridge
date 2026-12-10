"""持久 operation 日志（SQLite）。

connector 在真正调用本地业务前先登记投递与稳定标识，因此重启后可以：
``claimed``／``unknown`` 的写工具先按 operation_id 对账，``executed`` 的直接回执，
``submitted`` 的终态永不重复执行。日志同时保存回执所需的最小重放材料
（delivery_attempt、lease_token、payload_hash、receipt_id、completed_at）。
"""

import json
import sqlite3
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from fridge_bridge.contracts import Delivery

# 状态机：
# claimed   已登记投递，尚未得到业务结果
# unknown   执行结果未知（传输失败或本地返回不符契约），按退避重试或先对账
# executed  已有业务结果，待回执（重启后据此重投，不重复执行）
# submitted relay 已确认（终态，不重复执行）
# stale     投递租约在本地执行前已失效，等 relay 以新租约重新投递
# rejected  内容与既有登记冲突或工具无法分派（终态）
# abandoned 超出对账窗口或 relay 拒绝该回执（终态，需人工核对）
OPEN_STATES = ("claimed", "unknown", "executed")
TERMINAL_STATES = ("submitted", "rejected", "abandoned")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS operation_journal (
    execution_id TEXT PRIMARY KEY,
    command_id TEXT NOT NULL,
    tool TEXT NOT NULL,
    operation_id TEXT,
    payload_hash TEXT NOT NULL,
    request_id TEXT NOT NULL,
    context_id TEXT NOT NULL,
    arguments TEXT NOT NULL,
    attempt INTEGER NOT NULL,
    lease_token TEXT NOT NULL,
    accepted_at TEXT NOT NULL,
    execution_not_after TEXT NOT NULL,
    deadline_at REAL NOT NULL,
    status TEXT NOT NULL,
    business_result TEXT,
    receipt_id TEXT,
    completed_at TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at REAL NOT NULL,
    last_error TEXT,
    updated_at REAL NOT NULL
)
"""

_COLUMNS = (
    "execution_id, command_id, tool, operation_id, payload_hash, request_id, context_id, "
    "arguments, attempt, lease_token, accepted_at, execution_not_after, deadline_at, status, "
    "business_result, receipt_id, completed_at, attempts, next_attempt_at, last_error"
)


def epoch(stamp: datetime) -> float:
    return stamp.timestamp()


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class Row:
    """日志里的一条工具执行记录。"""

    execution_id: str
    command_id: str
    tool: str
    operation_id: str | None
    payload_hash: str
    request_id: str
    context_id: str
    arguments: dict
    attempt: int
    lease_token: str
    accepted_at: str
    execution_not_after: str
    deadline_at: float
    status: str
    business_result: dict | None
    receipt_id: str | None
    completed_at: str | None
    attempts: int
    last_error: str | None


def _row(values: sqlite3.Row) -> Row:
    """按列名装配，避免位置错位。"""
    data = {name: values[name] for name in Row.__annotations__}
    data["arguments"] = json.loads(data["arguments"])
    if data["business_result"] is not None:
        data["business_result"] = json.loads(data["business_result"])
    return Row(**data)


class Journal:
    """单文件 SQLite 日志；跨线程访问由内部锁串行化。"""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._closed = False
        self._db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA synchronous=FULL")
            self._db.execute(_SCHEMA)

    def close(self) -> None:
        """幂等关闭：重复关闭（例如测试里重启后再次清理）不报错。"""
        with self._lock:
            if self._closed:
                return
            self._db.close()
            self._closed = True

    # ---- 读 ----

    def get(self, execution_id: str) -> Row | None:
        with self._lock:
            values = self._db.execute(
                f"SELECT {_COLUMNS} FROM operation_journal WHERE execution_id = ?", (execution_id,)
            ).fetchone()
        return _row(values) if values else None

    def pending_count(self) -> int:
        marks = ", ".join("?" * len(OPEN_STATES))
        with self._lock:
            return self._db.execute(
                f"SELECT COUNT(*) FROM operation_journal WHERE status IN ({marks})", OPEN_STATES
            ).fetchone()[0]

    def due(self, now: datetime) -> list[Row]:
        """需要在本轮处理的行：未完成且退避时间已到。"""
        marks = ", ".join("?" * len(OPEN_STATES))
        with self._lock:
            values = self._db.execute(
                f"SELECT {_COLUMNS} FROM operation_journal "
                f"WHERE status IN ({marks}) AND next_attempt_at <= ? ORDER BY next_attempt_at",
                (*OPEN_STATES, epoch(now)),
            ).fetchall()
        return [_row(item) for item in values]

    # ---- 写 ----

    def record(self, delivery: Delivery, now: datetime, *, deadline_at: float) -> tuple[Row, bool]:
        """登记一次投递，返回 (行, 是否本轮新登记)。

        同一 execution_id 的新投递只更新租约材料；已终态的行不降级。
        """
        row = self.get(delivery.execution_id)
        if row is None:
            with self._lock:
                self._db.execute(
                    "INSERT INTO operation_journal (execution_id, command_id, tool, operation_id, "
                    "payload_hash, request_id, context_id, arguments, attempt, lease_token, "
                    "accepted_at, execution_not_after, deadline_at, status, attempts, "
                    "next_attempt_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'claimed', 0, ?, ?)",
                    (
                        delivery.execution_id,
                        delivery.command_id,
                        delivery.tool,
                        delivery.operation_id,
                        delivery.payload_hash,
                        delivery.request_id,
                        delivery.context_id,
                        json.dumps(delivery.arguments, ensure_ascii=False, sort_keys=True),
                        delivery.delivery_attempt,
                        delivery.lease_token,
                        delivery.accepted_at.isoformat(),
                        delivery.execution_not_after.isoformat(),
                        deadline_at,
                        epoch(now),
                        epoch(now),
                    ),
                )
            return self.get(delivery.execution_id), True
        renewed = row.status not in TERMINAL_STATES
        self._update(
            row.execution_id,
            status="claimed" if row.status == "stale" else row.status,
            attempt=delivery.delivery_attempt,
            lease_token=delivery.lease_token,
            command_id=delivery.command_id,
            execution_not_after=delivery.execution_not_after.isoformat(),
            deadline_at=deadline_at,
            now=now,
        )
        return self.get(delivery.execution_id), renewed

    def mark_unknown(
        self, execution_id: str, *, error: str, next_attempt_at: datetime, now: datetime
    ) -> Row:
        row = self.get(execution_id)
        return self._update(
            execution_id,
            status="unknown",
            attempts=(row.attempts + 1) if row else 1,
            last_error=error,
            next_attempt_at=epoch(next_attempt_at),
            now=now,
        )

    def mark_executed(
        self,
        execution_id: str,
        *,
        result: dict,
        receipt_id: str,
        completed_at: datetime,
        now: datetime,
    ) -> Row:
        return self._update(
            execution_id,
            status="executed",
            business_result=json.dumps(result, ensure_ascii=False, sort_keys=True),
            receipt_id=receipt_id,
            completed_at=completed_at.isoformat(),
            last_error=None,
            now=now,
        )

    def mark_submitted(self, execution_id: str, *, mode: str, now: datetime) -> Row:
        return self._update(execution_id, status="submitted", last_error=mode, now=now)

    def set_completed_at(self, execution_id: str, *, completed_at: datetime, now: datetime) -> Row:
        """修正回执完成时间（不改结果内容，receipt_id 与 result_hash 保持不变）。"""
        return self._update(execution_id, completed_at=completed_at.isoformat(), now=now)

    def mark_stale(self, execution_id: str, *, reason: str, now: datetime) -> Row:
        row = self.get(execution_id)
        return self._update(
            execution_id,
            status="stale",
            attempts=(row.attempts + 1) if row else 1,
            last_error=reason,
            now=now,
        )

    def mark_rejected(self, execution_id: str, *, code: str, now: datetime) -> Row:
        row = self.get(execution_id)
        return self._update(
            execution_id,
            status="rejected",
            attempts=(row.attempts + 1) if row else 1,
            last_error=code,
            now=now,
        )

    def mark_abandoned(self, execution_id: str, *, reason: str, now: datetime) -> Row:
        return self._update(execution_id, status="abandoned", last_error=reason, now=now)

    def _update(self, execution_id: str, *, now: datetime, **fields) -> Row:
        fields["updated_at"] = epoch(now)
        assignments = ", ".join(f"{name} = ?" for name in fields)
        with self._lock:
            self._db.execute(
                f"UPDATE operation_journal SET {assignments} WHERE execution_id = ?",
                (*fields.values(), execution_id),
            )
        row = self.get(execution_id)
        if row is None:
            raise KeyError(f"日志中没有该执行记录：{execution_id}")
        return row
