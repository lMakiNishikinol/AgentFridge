import json
import logging
import sys
from contextvars import ContextVar
from datetime import UTC, datetime

request_id_context: ContextVar[str | None] = ContextVar("request_id", default=None)
SAFE_FIELDS = (
    "request_id",
    "method",
    "path",
    "status",
    "duration_ms",
    "exception_type",
    "event_id",
    "task_id",
    "state",
    "error_code",
)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "event": record.getMessage(),
            "request_id": getattr(record, "request_id", None) or request_id_context.get(),
        }
        for field in SAFE_FIELDS:
            if field != "request_id" and hasattr(record, field):
                entry[field] = getattr(record, field)
        # Deliberately omit request bodies, headers, query strings, exception text and traceback.
        return json.dumps(entry, ensure_ascii=True)


def configure_logging(level: str) -> None:
    logger = logging.getLogger("agentfridge")
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logger.handlers = [handler]
    logger.setLevel(level)
    logger.propagate = False
    server_logger = logging.getLogger("uvicorn.error")
    server_logger.handlers = [handler]
    server_logger.propagate = False
    # Uvicorn's default access log contains raw query strings. Our request log replaces it.
    logging.getLogger("uvicorn.access").disabled = True
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
