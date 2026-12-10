from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="AF_RELAY_", env_file=ROOT / ".env", extra="ignore", hide_input_in_errors=True
    )
    env: Literal["local", "test", "production"] = "local"
    database_url: SecretStr
    test_database_url: SecretStr | None = None
    lease_keys: dict[str, SecretStr]
    current_key_id: str = "local-1"
    allowed_hosts: list[str] = ["127.0.0.1", "localhost"]
    allowed_origins: list[str] = ["http://127.0.0.1:8010", "http://localhost:8010"]
    db_ssl_ca: str | None = None
    lease_seconds: int = Field(default=10, ge=1, le=30)
    execution_seconds: int = Field(default=20, ge=2, le=120)
    reply_seconds: int = Field(default=25, ge=3, le=180)
    offline_seconds: int = Field(default=45, ge=1, le=300)
    # 新注册 grant 的最长有效期；默认 5 分钟，部署可放宽到 7 天。
    grant_ttl_max_seconds: int = Field(default=300, ge=60, le=604800)
    reconcile_seconds: int = Field(default=86400, ge=60, le=604800)
    queue_limit: int = Field(default=20, ge=1, le=100)
    poll_seconds: float = Field(default=0.25, ge=0.01, le=1)
    max_request_bytes: int = Field(default=131072, ge=1024, le=1048576)
    max_result_bytes: int = Field(default=262144, ge=1024, le=1048576)

    @model_validator(mode="after")
    def boundaries(self):
        url = make_url(self.database_url.get_secret_value())
        if url.drivername != "postgresql+psycopg" or not (url.database or "").endswith(
            ("_relay", "_relay_test")
        ):
            raise ValueError(
                "Relay requires its own PostgreSQL database ending in _relay or _relay_test"
            )
        if self.env == "test" and not url.database.endswith("_relay_test"):
            raise ValueError("Tests require a _relay_test database")
        if self.current_key_id not in self.lease_keys or any(
            len(v.get_secret_value()) < 32 for v in self.lease_keys.values()
        ):
            raise ValueError("An active lease key and at least 32 characters per key are required")
        if not self.allowed_hosts or any("*" in h or "://" in h for h in self.allowed_hosts):
            raise ValueError("Explicit hostnames are required")
        for origin in self.allowed_origins:
            parsed = urlsplit(origin)
            if (
                parsed.scheme not in {"http", "https"}
                or not parsed.hostname
                or parsed.path
                or parsed.query
                or parsed.fragment
                or parsed.username
                or "*" in origin
            ):
                raise ValueError("Origins must be exact scheme://host[:port] values")
            if self.env == "production" and parsed.scheme != "https":
                raise ValueError("Production origins require HTTPS")
        if self.reply_seconds <= self.execution_seconds:
            raise ValueError("The reply deadline must exceed the execution deadline")
        if self.env == "production" and not self.db_ssl_ca:
            raise ValueError("Production relay PostgreSQL requires a trusted CA")
        return self
