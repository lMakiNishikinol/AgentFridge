from datetime import UTC, datetime, timedelta

from app.chat.service import _is_household_input_conflict, _remaining_execution_seconds
from app.core.errors import AppError
from app.jobs.service import _terminal_error_code, _terminal_error_message


def test_household_conflict_classifier_only_allows_household_input_retry():
    assert _is_household_input_conflict(
        AppError(409, "VERSION_CONFLICT", "conflict", details={"resource": "household_input"})
    )
    assert not _is_household_input_conflict(
        AppError(409, "VERSION_CONFLICT", "conflict", details={"resource": "profile"})
    )
    assert not _is_household_input_conflict(AppError(503, "UPSTREAM_TIMEOUT", "timeout"))


def test_worker_deadline_never_returns_negative_remaining_time():
    now = datetime.now(UTC)
    assert _remaining_execution_seconds(now + timedelta(seconds=3), now) == 3
    assert _remaining_execution_seconds(now - timedelta(seconds=1), now) == 0


def test_retryable_terminal_error_is_readable_and_preserves_conflict_reason():
    assert _terminal_error_code("VERSION_CONFLICT", retryable=True) == (
        "VERSION_CONFLICT_RETRY_EXHAUSTED"
    )
    assert "自动重试已用尽" in _terminal_error_message("VERSION_CONFLICT", retryable=True)
    assert _terminal_error_code("UPSTREAM_UNAVAILABLE", retryable=True) == ("UPSTREAM_UNAVAILABLE")
    assert _terminal_error_message("UPSTREAM_UNAVAILABLE", retryable=True) == (
        "任务未能自动恢复，已终止"
    )
    assert _terminal_error_code(None, retryable=False) == "WORKER_LEASE_EXPIRED"
