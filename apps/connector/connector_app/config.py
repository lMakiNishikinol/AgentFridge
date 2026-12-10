"""connector 运行配置：全部来自环境变量（``AF_CONNECTOR_`` 前缀），不写死地址与令牌。"""

from pathlib import Path
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[1]


def _origin(name: str, value: str) -> str:
    """校验地址为不含凭据／路径／查询的 origin；仅回环地址允许明文 HTTP。"""
    url = urlsplit(value)
    if (
        url.scheme not in {"http", "https"}
        or not url.hostname
        or url.path not in {"", "/"}
        or url.query
        or url.fragment
        or url.username
        or url.password
    ):
        raise ValueError(f"{name} 必须是不含凭据、路径和查询的 origin")
    loopback = url.hostname in {"127.0.0.1", "localhost", "::1"}
    if url.scheme != "https" and not (url.scheme == "http" and loopback):
        raise ValueError(f"{name} 要求 HTTPS，仅回环地址允许 HTTP")
    return value.rstrip("/")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="AF_CONNECTOR_",
        env_file=ROOT / ".env",
        extra="ignore",
        hide_input_in_errors=True,
    )

    # 公网 relay
    relay_url: str
    relay_token: SecretStr
    # 本地业务（T 服务）HTTP
    business_url: str
    business_token: SecretStr
    business_health_path: str = "/healthz"
    # 本机身份与持久 operation 日志
    consumer_id: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,64}$")
    journal_path: Path = ROOT / "var" / "connector.sqlite3"
    # 领取／续租／心跳节奏
    poll_wait_seconds: float = Field(default=15, ge=0, le=15)
    renew_seconds: float = Field(default=3, ge=0.1, le=5)
    heartbeat_seconds: float = Field(default=10, ge=0.1, le=15)
    # 网络失败退避
    retry_base_seconds: float = Field(default=1.0, ge=0.05, le=60)
    retry_max_seconds: float = Field(default=60, ge=1, le=600)
    # 本地对账窗口，应与 relay 的 reconcile_seconds 一致
    reconcile_seconds: int = Field(default=86400, ge=60, le=604800)
    business_timeout_seconds: float = Field(default=20, ge=1, le=120)
    claim_attempts: int = Field(default=3, ge=1, le=10)

    @model_validator(mode="after")
    def boundaries(self):
        object.__setattr__(self, "relay_url", _origin("relay_url", self.relay_url))
        object.__setattr__(self, "business_url", _origin("business_url", self.business_url))
        for name in ("relay_token", "business_token"):
            if len(getattr(self, name).get_secret_value()) < 32:
                raise ValueError(f"{name} 至少 32 个字符")
        if not self.business_health_path.startswith("/"):
            raise ValueError("business_health_path 必须以 / 开头")
        if self.retry_max_seconds < self.retry_base_seconds:
            raise ValueError("retry_max_seconds 不得小于 retry_base_seconds")
        if self.renew_seconds >= self.poll_wait_seconds and self.poll_wait_seconds > 0:
            raise ValueError("renew_seconds 必须小于 poll_wait_seconds，否则租约先于一次领取过期")
        return self

    @property
    def claim_timeout_seconds(self) -> float:
        """一次领取的 HTTP 超时：relay 会持住连接直到 wait_seconds 用完。"""
        return self.poll_wait_seconds + 10.0
