"""``python -m connector_app``：按环境变量装配并运行 connector。"""

import contextlib
import logging
import signal
import sys

import httpx

from connector_app.app import Connector
from connector_app.business import BusinessClient
from connector_app.config import Settings
from connector_app.journal import Journal
from connector_app.relay import RelayClient

logger = logging.getLogger("agentfridge.connector")


def build(settings: Settings) -> Connector:
    """装配 relay／本地业务客户端与持久日志。"""
    relay = RelayClient(
        httpx.Client(base_url=settings.relay_url, timeout=settings.claim_timeout_seconds),
        settings.relay_token,
    )
    business = BusinessClient(
        httpx.Client(base_url=settings.business_url, timeout=settings.business_timeout_seconds),
        settings.business_token,
    )
    return Connector(settings, relay, business, Journal(settings.journal_path))


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        settings = Settings()
    except ValueError as exc:
        logger.error("配置不完整或非法：%s", exc)
        return 2
    connector = build(settings)

    def shutdown(*_args):
        logger.info("收到退出信号，正在优雅停止")
        connector.request_shutdown()

    for name in ("SIGINT", "SIGTERM"):
        handle = getattr(signal, name, None)
        if handle is not None:
            with contextlib.suppress(ValueError):  # 非主线程运行时不可注册信号
                signal.signal(handle, shutdown)

    try:
        connector.run()
    finally:
        connector.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
