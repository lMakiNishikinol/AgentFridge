"""JSON-lines logging with size rotation.

Named ``logs`` (not ``logging``) so no module in this package can shadow the
standard library one. Only diagnostics go here: the event packets and
``state.db`` are the authority.
"""

from __future__ import annotations

import json
import os
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


@dataclass
class JsonlLogger:
    path: Path
    level: str = "INFO"
    max_bytes: int = 8 * 1024 * 1024
    backups: int = 3
    echo: bool = True
    _level: int = field(init=False, default=0)
    _writes: int = field(init=False, default=0)

    LEVELS = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40}
    ROTATE_EVERY = 32

    def __post_init__(self) -> None:
        self._level = self.LEVELS.get(self.level.upper(), 20)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _rotate(self) -> None:
        try:
            if self.path.stat().st_size < self.max_bytes:
                return
        except OSError:
            return
        for index in range(self.backups, 0, -1):
            older = self.path.with_suffix(self.path.suffix + f".{index}")
            newer = (
                self.path
                if index == 1
                else self.path.with_suffix(self.path.suffix + f".{index - 1}")
            )
            if newer.exists():
                os.replace(newer, older)

    def log(self, level: str, event: str, **fields: Any) -> None:
        if self.LEVELS.get(level.upper(), 20) < self._level:
            return
        record = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "level": level.upper(),
            "event": event,
            **fields,
        }
        line = json.dumps(record, ensure_ascii=False, default=str)
        self._writes += 1
        # stat() on every line is measurable on a phone; rotating is not urgent.
        if self._writes == 1 or self._writes % self.ROTATE_EVERY == 0:
            self._rotate()
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
        if self.echo:
            print(line, file=sys.stdout, flush=True)

    def debug(self, event: str, **fields: Any) -> None:
        self.log("DEBUG", event, **fields)

    def info(self, event: str, **fields: Any) -> None:
        self.log("INFO", event, **fields)

    def warning(self, event: str, **fields: Any) -> None:
        self.log("WARNING", event, **fields)

    def error(self, event: str, **fields: Any) -> None:
        self.log("ERROR", event, **fields)


class NullLogger:
    """Logger stand-in for tests and for ``selftest`` without a data dir."""

    path = None
    echo = False

    def log(self, level: str, event: str, **fields: Any) -> None:
        return None

    def debug(self, event: str, **fields: Any) -> None:
        return None

    info = warning = error = debug


def monotonic() -> float:
    return time.monotonic()
