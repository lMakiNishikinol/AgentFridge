"""⑤分派表封闭性、环境变量配置与领取重试。"""

import pytest
from conftest import make_delivery, make_settings
from fridge_bridge.contracts import WRITE_TOOLS
from pydantic import ValidationError

from connector_app.app import Outcome
from connector_app.config import Settings
from connector_app.dispatch import CAPABILITIES, DISPATCH, ROUTES, DispatchError, route_for


def test_dispatch_table_covers_t01_to_t07():
    """⑤ 分派表固定为 T01—T07，写工具集合与 bridge 契约一致。"""
    assert [route.code for route in ROUTES] == [f"T0{index}" for index in range(1, 8)]
    assert len(DISPATCH) == 7
    assert set(CAPABILITIES) == {route.tool for route in ROUTES}
    assert {route.tool for route in ROUTES if route.write} == set(WRITE_TOOLS)

    paths = [route.execute_path for route in ROUTES]
    assert len(set(paths)) == 7
    assert all(path.startswith("/v1/tools/") for path in paths)
    assert all(path.endswith(route.tool) for path, route in zip(paths, ROUTES, strict=True))


def test_dispatch_rejects_unknown_tool():
    """⑤ 分派表拒绝未知工具与任何 URL 形态的“工具名”。"""
    for tool in ("fridge_shell", "fridge_sql", "http://evil.example/v1/tools/x", ""):
        with pytest.raises(DispatchError):
            route_for(tool)


def test_settings_come_from_environment_only(tmp_path):
    """配置缺少必填项时直接失败，不静默使用默认地址或令牌。"""
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            relay_url="http://127.0.0.1:8010",
            relay_token="r" * 32,
            business_url="http://127.0.0.1:8000",
            consumer_id="connector_1",
            journal_path=tmp_path / "connector.sqlite3",
        )


def test_settings_reject_plaintext_remote_and_short_credentials(tmp_path):
    with pytest.raises(ValidationError):
        make_settings(tmp_path, relay_url="http://relay.example.com")
    with pytest.raises(ValidationError):
        make_settings(tmp_path, business_url="https://business.example.com/v1")
    with pytest.raises(ValidationError):
        make_settings(tmp_path, business_token="too-short")
    with pytest.raises(ValidationError):
        make_settings(tmp_path, renew_seconds=10)


def test_claim_retry_reuses_same_claim_id(harness):
    """领取响应丢失时沿用同一 claim_id 重试，避免产生两条领取记录。"""
    h = harness([make_delivery()])
    h.relay.claim_failures = 2
    assert h.connector.run_once() is Outcome.DONE

    assert len(h.relay.claim_calls) == 3
    assert len({call["claim_id"] for call in h.relay.claim_calls}) == 1
    assert len(h.slept) == 2
    assert len(h.business.executions) == 1
