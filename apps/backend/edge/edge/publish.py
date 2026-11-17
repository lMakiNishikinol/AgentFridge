"""Atomic event-packet publication plus a sqlite outbox.

Order matters: validate -> write to ``.tmp-<uuid>`` -> fsync -> rename -> insert
outbox row. A half-written packet therefore never becomes visible, and a packet
is never visible without a queue row (rollback removes it).

Three side paths exist on purpose:
  * ``candidates/``  motion-only candidates that must be kept but not published;
  * ``failed/``      packets that could not be published (bytes are never lost);
  * ``reconcile()``  re-queues a packet whose outbox row was lost in a crash.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import PublishConfig
from .contract import (
    EXTENSIONS, ContractViolation, EventMaterial, build_metadata, sha256_hex,
    validate_files, validate_metadata, validate_packet, validate_source,
)

TMP_PREFIX = ".tmp-"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS outbox (
    event_id   TEXT PRIMARY KEY,
    sha256     TEXT NOT NULL,
    state      TEXT NOT NULL CHECK (state IN ('pending', 'acked', 'failed')),
    attempts   INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    created_at TEXT NOT NULL,
    bytes      INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS outbox_state ON outbox (state);
"""

_ADD_BYTES_COLUMN = "ALTER TABLE outbox ADD COLUMN bytes INTEGER NOT NULL DEFAULT 0"


class QueueFull(RuntimeError):
    """Raised when the pending queue would exceed its byte budget."""


class DuplicateEvent(RuntimeError):
    """Raised when an event id already exists on disk."""


@dataclass(frozen=True, slots=True)
class PublishResult:
    event_id: str
    path: Path
    contract_mode: str
    queue_bytes: int


@dataclass(frozen=True, slots=True)
class CandidateResult:
    candidate_id: str
    path: Path


class Publisher:
    def __init__(self, config: PublishConfig, logger: Any = None) -> None:
        self._config = config
        self._log = logger
        self._root = Path(config.data_dir)
        self._events = self._root / "events"
        self._candidates = self._root / "candidates"
        self._failed = self._root / "failed"
        self._db_path = self._root / "state.db"

    # -- layout ----------------------------------------------------------
    @property
    def root(self) -> Path:
        return self._root

    @property
    def events_dir(self) -> Path:
        return self._events

    @property
    def candidates_dir(self) -> Path:
        return self._candidates

    def ensure_layout(self) -> int:
        """Create directories, initialise the outbox, drop stale temp dirs."""
        for directory in (self._events, self._candidates, self._failed):
            directory.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.executescript(_SCHEMA)
            try:
                connection.execute(_ADD_BYTES_COLUMN)
            except sqlite3.Error:
                pass  # already migrated
        removed = self.cleanup_temp()
        self._recount_pending_bytes()
        self.reconcile()
        return removed

    def cleanup_temp(self) -> int:
        removed = 0
        if not self._root.exists():
            return 0
        for entry in self._root.iterdir():
            if entry.is_dir() and entry.name.startswith(TMP_PREFIX):
                shutil.rmtree(entry, ignore_errors=True)
                removed += 1
        return removed

    def reconcile(self) -> int:
        """Make disk and outbox agree in both directions.

        * packet on disk, no row        -> verify bytes, then queue it;
        * pending row, no packet        -> ``failed`` (a rename lost in a crash
          cannot be re-sent);
        * pending row whose bytes fail  -> ``failed`` (bad eMMC write must not
          block the head of the queue forever);
        * failed row whose packet exists-> move the packet to ``failed/``;
        * unreadable orphan packet      -> move it to ``failed/<id>.invalid``.
        """
        if not self._root.exists():
            return 0
        rows = {row["event_id"]: row for row in self._all_rows()}
        added = 0
        lost = 0
        corrupt = 0
        for event_id, row in rows.items():
            packet = self._events / event_id
            if row["state"] == "pending":
                if not packet.is_dir():
                    self._mark_failed(event_id, "packet_missing_on_disk")
                    lost += 1
                    continue
                try:
                    verify_packet_dir(packet)
                except Exception:  # noqa: BLE001 - quarantine instead of retrying forever
                    self._mark_failed(event_id, "packet_bytes_invalid")
                    corrupt += 1
                    continue
                if not row["bytes"]:
                    with self._connect() as connection:
                        connection.execute(
                            "UPDATE outbox SET bytes = ? WHERE event_id = ?",
                            (_dir_bytes(packet), event_id),
                        )
            elif row["state"] == "failed" and packet.is_dir():
                self._move_out_of_events(packet, self._failed / event_id)
        for packet in sorted(entry for entry in self._events.iterdir() if entry.is_dir()):
            if packet.name in rows:
                continue
            try:
                verify_packet_dir(packet)
                metadata = json.loads((packet / "metadata.json").read_text(encoding="utf-8"))
                digest = metadata["frames"][0]["sha256"]
            except Exception:  # noqa: BLE001 - unreadable packets are quarantined
                self._move_out_of_events(packet, self._failed / f"{packet.name}.invalid")
                self._info("orphan_packet_quarantined", event_id=packet.name)
                continue
            self._insert_row(
                packet.name, digest, state="pending", size=_dir_bytes(packet)
            )
            added += 1
        if added:
            self._info("orphans_requeued", count=added)
        if lost:
            self._info("pending_packet_missing", count=lost)
        if corrupt:
            self._info("pending_packet_corrupt", count=corrupt)
        return added

    def _mark_failed(self, event_id: str, reason: str) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE outbox SET state = 'failed', last_error = ? WHERE event_id = ?",
                (reason, event_id),
            )

    def _move_out_of_events(self, packet: Path, destination: Path) -> None:
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            if destination.exists():
                shutil.rmtree(destination, ignore_errors=True)
            shutil.move(str(packet), str(destination))
        except OSError:
            self._info("quarantine_failed", event_id=packet.name)

    def _recount_pending_bytes(self) -> None:
        """Recompute the cached counter; called once at start-up, so cost is fine."""
        if not self._root.exists():
            return
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT event_id, bytes FROM outbox WHERE state = 'pending'"
            ).fetchall()
            for row in rows:
                packet = self._events / row["event_id"]
                actual = _dir_bytes(packet)
                if actual != row["bytes"]:
                    connection.execute(
                        "UPDATE outbox SET bytes = ? WHERE event_id = ?",
                        (actual, row["event_id"]),
                    )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._db_path, timeout=15.0)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=FULL")
            connection.execute("PRAGMA busy_timeout=15000")
        except sqlite3.Error:
            pass
        return connection

    def _insert_row(self, event_id: str, digest: str, *, state: str, size: int = 0) -> None:
        with self._connect() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO outbox (event_id, sha256, state, attempts, created_at, bytes)"
                " VALUES (?, ?, ?, 0, ?, ?)",
                (
                    event_id,
                    digest,
                    state,
                    datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    size,
                ),
            )

    # -- queue -----------------------------------------------------------
    def _all_rows(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute("SELECT * FROM outbox").fetchall()
        return [dict(row) for row in rows]

    def pending(self, limit: int | None = None) -> list[dict[str, Any]]:
        query = "SELECT * FROM outbox WHERE state = 'pending' ORDER BY created_at"
        params: tuple[Any, ...] = ()
        if limit is not None:
            query += " LIMIT ?"
            params = (limit,)
        with self._connect() as connection:
            rows = connection.execute(query, params).fetchall()
        return [dict(row) for row in rows]

    def pending_bytes(self) -> int:
        """O(1): the size is cached in the outbox, never re-walked per publish."""
        with self._connect() as connection:
            row = connection.execute(
                "SELECT COALESCE(SUM(bytes), 0) AS total FROM outbox WHERE state = 'pending'"
            ).fetchone()
        return int(row["total"]) if row is not None else 0

    def mark_acked(self, event_id: str) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE outbox SET state = 'acked', last_error = NULL WHERE event_id = ?",
                (event_id,),
            )

    def mark_attempt(self, event_id: str, error: str) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE outbox SET attempts = attempts + 1, last_error = ? WHERE event_id = ?",
                (error[:500], event_id),
            )

    def prune_acked(self, keep: int | None = None) -> int:
        """Delete the oldest acknowledged packets beyond the retention limit.

        The row is deleted only after the directory is gone (or was already
        gone), so a failed rmtree can never resurrect a delivered event.
        """
        limit = self._config.keep_acked_events if keep is None else keep
        if limit < 0:
            return 0
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT event_id FROM outbox WHERE state = 'acked' ORDER BY created_at DESC"
            ).fetchall()
        removed: list[str] = []
        with self._connect() as connection:
            for row in rows[limit:]:
                event_id = row["event_id"]
                packet = self._events / event_id
                if packet.exists():
                    shutil.rmtree(packet, ignore_errors=True)
                if packet.exists():
                    # Still there: keep the row so the next prune can retry.
                    self._info("prune_skipped", event_id=event_id)
                    continue
                connection.execute("DELETE FROM outbox WHERE event_id = ?", (event_id,))
                removed.append(event_id)
        if removed:
            self._info("acked_pruned", count=len(removed))
        return len(removed)

    def prune_candidates(self, keep: int | None = None) -> list[str]:
        removed = _prune_dirs(
            self._candidates, self._config.keep_candidates if keep is None else keep
        )
        if removed:
            self._info("candidates_pruned", count=len(removed), names=removed[:10])
        return removed

    def prune_failed(self, keep: int | None = None) -> list[str]:
        removed = _prune_dirs(
            self._failed, self._config.keep_failed_packets if keep is None else keep
        )
        if removed:
            # Dropping preserved bytes is data loss and must never be silent.
            self._info("preserved_pruned", count=len(removed), names=removed[:10])
        return removed

    # -- publish ---------------------------------------------------------
    def publish(self, material: EventMaterial, source: dict[str, Any] | None = None) -> PublishResult:
        metadata = build_metadata(material)
        files = material.frame_files()
        mode = validate_packet(metadata, files)
        source_record = {
            "contract_mode": mode,
            "event_id": material.event_id,
            "direction": material.direction,
            "zones": list(material.zones),
            "crop_frame_id": material.crop_frame_id,
            **material.source_record(),
            "extras": source or {},
        }
        validate_source(source_record, metadata)

        metadata_text = _dumps(metadata)
        source_text = _dumps(source_record)
        incoming = len(material.crop) + len(metadata_text.encode("utf-8")) + len(source_text.encode("utf-8"))
        queue_bytes = self.pending_bytes()
        if queue_bytes + incoming > self._config.max_queue_bytes:
            raise QueueFull(
                f"待交付队列将超过上限 {self._config.max_queue_bytes} 字节"
                f"（当前 {queue_bytes}，本次 {incoming}）"
            )

        target = self._events / material.event_id
        if target.exists():
            raise DuplicateEvent(material.event_id)

        tmp = self._root / f"{TMP_PREFIX}{uuid.uuid4().hex}"
        tmp.mkdir(parents=True, exist_ok=False)
        try:
            for frame_id, payload, media_type in files:
                _write_bytes(tmp / f"{frame_id}{EXTENSIONS[media_type]}", payload)
            _write_text(tmp / "metadata.json", metadata_text)
            _write_text(tmp / "source.json", source_text)
            _fsync_dir(tmp)
            os.replace(tmp, target)
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise

        try:
            self._insert_row(
                material.event_id,
                metadata["frames"][0]["sha256"],
                state="pending",
                size=_dir_bytes(target),
            )
        except BaseException:
            shutil.rmtree(target, ignore_errors=True)
            raise
        _fsync_dir(self._events.parent)

        self._info(
            "event_published",
            event_id=material.event_id,
            direction=material.direction,
            contract_mode=mode,
            frames=len(files),
            bytes=incoming,
        )
        return PublishResult(
            event_id=material.event_id,
            path=target,
            contract_mode=mode,
            queue_bytes=queue_bytes + incoming,
        )

    def write_candidate(
        self,
        material: EventMaterial,
        *,
        reason: str,
        source: dict[str, Any] | None = None,
    ) -> CandidateResult:
        """Keep a motion-only candidate locally without claiming a direction.

        A motion blob is not an object trajectory, so it is not submitted as a
        confirmed event; the crop and the zone history stay reviewable instead.
        """
        target = self._candidates / material.event_id
        if target.exists():
            raise DuplicateEvent(material.event_id)
        payload = {
            "candidate_id": material.event_id,
            "occurred_at": material.occurred_at.isoformat(),
            "reason": reason,
            "direction_hint": material.direction,
            "zones": list(material.zones),
            "motion_observed": material.motion_observed,
            "detector_version": material.detector_version,
            "tracker_version": material.tracker_version,
            "crop_frame_id": material.crop_frame_id,
            **material.source_record(),
            "extras": source or {},
        }
        tmp = self._root / f"{TMP_PREFIX}{uuid.uuid4().hex}"
        tmp.mkdir(parents=True, exist_ok=False)
        try:
            _write_bytes(
                tmp / f"{material.crop_frame_id}{EXTENSIONS[material.media_type]}", material.crop
            )
            _write_text(tmp / "candidate.json", _dumps(payload))
            _fsync_dir(tmp)
            os.replace(tmp, target)
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        return CandidateResult(candidate_id=material.event_id, path=target)

    def write_candidate_note(self, payload: dict[str, Any]) -> Path:
        """A tiny reviewable record (no images) for motion we must not publish."""
        target = self._candidates / f"note-{uuid.uuid4().hex[:12]}"
        temp = self._root / f"{TMP_PREFIX}{uuid.uuid4().hex}"
        temp.mkdir(parents=True, exist_ok=False)
        try:
            _write_text(temp / "note.json", _dumps(payload))
            _fsync_dir(temp)
            os.replace(temp, target)
        except BaseException:
            shutil.rmtree(temp, ignore_errors=True)
            raise
        return target

    def preserve_failed(self, material: EventMaterial, *, reason: str) -> Path | None:
        """Best-effort dump of an unpublished packet so bytes are never lost."""
        target = self._failed / material.event_id
        try:
            target.mkdir(parents=True, exist_ok=False)
            _write_bytes(
                target / f"{material.crop_frame_id}{EXTENSIONS[material.media_type]}",
                material.crop,
            )
            _write_text(
                target / "failure.json",
                _dumps(
                    {
                        "event_id": material.event_id,
                        "reason": reason[:500],
                        "occurred_at": material.occurred_at.isoformat(),
                        "direction": material.direction,
                        "zones": list(material.zones),
                        "crop_sha256": sha256_hex(material.crop),
                        "crop_frame_id": material.crop_frame_id,
                        **material.source_record(),
                    }
                ),
            )
            return target
        except OSError:
            self._info("preserve_failed_error", event_id=material.event_id)
            return None

    # -- inspection ------------------------------------------------------
    def verify(self, event_id: str) -> str:
        return verify_packet_dir(self._events / event_id)

    def _info(self, event: str, **fields: Any) -> None:
        if self._log is not None:
            self._log.info(event, **fields)


def verify_packet_dir(path: Path) -> str:
    metadata = json.loads((path / "metadata.json").read_text(encoding="utf-8"))
    mode = validate_metadata(metadata)
    frame = metadata["frames"][0]
    media_type = frame["media_type"]
    frame_path = path / f"{frame['frame_id']}{EXTENSIONS[media_type]}"
    images = {entry for entry in path.iterdir() if entry.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}}
    if images != {frame_path}:
        raise ContractViolation("FRAME_SET_MISMATCH: 事件目录必须只含声明的裁剪图")
    validate_files(metadata, [(frame["frame_id"], frame_path.read_bytes(), media_type)])
    source = json.loads((path / "source.json").read_text(encoding="utf-8"))
    validate_source(source, metadata)
    return mode


def _dir_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    total = 0
    for entry in path.rglob("*"):
        if entry.is_file():
            try:
                total += entry.stat().st_size
            except OSError:
                continue
    return total


def _prune_dirs(root: Path, keep: int) -> list[str]:
    """Keep the newest ``keep`` entries of a side directory; return removed names."""
    if keep < 0 or not root.exists():
        return []
    entries = sorted(
        (entry for entry in root.iterdir() if entry.is_dir()),
        key=lambda entry: entry.stat().st_mtime,
        reverse=True,
    )
    removed: list[str] = []
    for entry in entries[keep:]:
        shutil.rmtree(entry, ignore_errors=True)
        if not entry.exists():
            removed.append(entry.name)
    return removed


def _write_bytes(path: Path, payload: bytes) -> None:
    with path.open("wb") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())


def _write_text(path: Path, text: str) -> None:
    _write_bytes(path, text.encode("utf-8"))


def _dumps(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _fsync_dir(path: Path) -> None:
    """Best effort: POSIX can fsync a directory, Windows cannot."""
    try:
        handle = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(handle)
    except OSError:
        pass
    finally:
        os.close(handle)
