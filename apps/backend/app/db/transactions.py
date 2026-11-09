"""Retry the whole local transaction, never a partially committed statement."""

import random
import time

from sqlalchemy.exc import DBAPIError


def run_transaction(session_factory, handler, *, attempts=5):
    """Handlers must contain database work only: no HTTP, files or other side effects."""
    for attempt in range(attempts):
        try:
            with session_factory.begin() as db:
                return handler(db)
        except DBAPIError as exc:
            if (
                getattr(exc.orig, "sqlstate", None) not in {"40001", "40P01"}
                or attempt + 1 == attempts
            ):
                raise
            time.sleep(random.uniform(0.005, 0.02) * (2**attempt))
