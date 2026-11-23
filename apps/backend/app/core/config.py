from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

BACKEND_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="AF_",
        env_file=BACKEND_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    env: Literal["local", "test", "production"] = "local"
    database_url: SecretStr
    test_database_url: SecretStr | None = None
    allowed_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    allowed_hosts: list[str] = ["localhost", "127.0.0.1"]
    cookie_name: Literal["agentfridge_session"] = "agentfridge_session"
    cookie_secure: bool = False
    session_ttl_seconds: int = Field(default=28800, ge=60, le=604800)
    login_account_limit: int = Field(default=10, ge=1, le=1000)
    login_ip_limit: int = Field(default=40, ge=1, le=10000)
    login_window_seconds: int = Field(default=300, ge=1, le=86400)
    db_pool_size: int = Field(default=5, ge=1, le=30)
    db_max_overflow: int = Field(default=5, ge=0, le=30)
    db_pool_timeout: int = Field(default=5, ge=1, le=60)
    db_connect_timeout: int = Field(default=5, ge=1, le=60)
    db_ssl_ca: str | None = None
    max_request_bytes: int = Field(default=20 * 1024 * 1024, ge=1024)
    sse_poll_seconds: float = Field(default=2, ge=0.05, le=60)
    sse_max_connection_seconds: float = Field(default=300, ge=1, le=3600)
    sse_max_connections: int = Field(default=20, ge=1, le=1000)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    memory_enabled: bool = False
    memory_space_id: str = ""
    memory_api_key: SecretStr | None = None
    seed_account: str = "demo"
    seed_password: SecretStr | None = None
    local_media_dir: Path = BACKEND_ROOT / ".local" / "media"
    health_reference_file: Path = BACKEND_ROOT / "app" / "profile" / "default_reference.json"
    long_storage_days: dict[
        Literal["fresh", "leftover", "snack", "unknown"], Annotated[int, Field(ge=1, le=3650)]
    ] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_deployment(self) -> "Settings":
        try:
            database = make_url(self.database_url.get_secret_value())
        except Exception as exc:
            raise ValueError("AF_DATABASE_URL must be a valid PostgreSQL URL") from exc
        if database.drivername != "postgresql+psycopg" or not database.database:
            raise ValueError("AF_DATABASE_URL must use postgresql+psycopg and name a database")
        if not self.allowed_hosts or any("*" in host for host in self.allowed_hosts):
            raise ValueError("AF_ALLOWED_HOSTS must contain explicit hostnames")
        if not self.allowed_origins:
            raise ValueError("AF_ALLOWED_ORIGINS must contain explicit origins")
        for origin in self.allowed_origins:
            parsed = urlsplit(origin)
            if (
                parsed.scheme not in {"http", "https"}
                or not parsed.hostname
                or parsed.username
                or parsed.password
                or parsed.path
                or parsed.query
                or parsed.fragment
                or "*" in origin
            ):
                raise ValueError("Origins must be exact scheme://host[:port] values")
            if self.env == "production" and parsed.scheme != "https":
                raise ValueError("Production origins must use HTTPS")
        if self.env == "production" and not self.cookie_secure:
            raise ValueError("Production requires AF_COOKIE_SECURE=true")
        if self.memory_enabled:
            if not self.memory_space_id.strip():
                raise ValueError("AF_MEMORY_SPACE_ID is required when memory is enabled")
            if self.memory_api_key is None or not self.memory_api_key.get_secret_value().strip():
                raise ValueError("AF_MEMORY_API_KEY is required when memory is enabled")
        return self
