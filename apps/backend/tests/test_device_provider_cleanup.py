from app.devices.worker import close_provider


def test_provider_without_close_is_supported():
    close_provider(object())


def test_provider_close_is_called_once():
    calls = []

    class Provider:
        def close(self):
            calls.append("closed")

    close_provider(Provider())
    assert calls == ["closed"]


def test_cleanup_preserves_original_error_and_sanitizes_logs(caplog):
    class Provider:
        def close(self):
            raise RuntimeError("private-provider-detail")

    try:
        try:
            raise ValueError("original-work-failure")
        finally:
            close_provider(Provider())
    except ValueError as error:
        assert str(error) == "original-work-failure"
    else:
        raise AssertionError("original error was swallowed")
    assert "device_provider_close_failed" in caplog.text
    assert "private-provider-detail" not in caplog.text
