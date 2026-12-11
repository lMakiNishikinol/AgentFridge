import re
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

from app.model_settings.constants import MODEL_NAME_MAX_LENGTH, MODEL_NAME_PATTERN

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
    seed_account: str = "demo"
    seed_password: SecretStr | None = None
    local_media_dir: Path = BACKEND_ROOT / ".local" / "media"
    health_reference_file: Path = BACKEND_ROOT / "app" / "profile" / "default_reference.json"
    long_storage_days: dict[
        Literal["fresh", "leftover", "snack", "unknown"], Annotated[int, Field(ge=1, le=3650)]
    ] = Field(default_factory=dict)
    # 云端运行时（华为云 AgentArts）；默认关闭，开启时端点与区域必填。
    agentarts_enabled: bool = False
    agentarts_endpoint: str | None = None
    agentarts_agent: str = Field(
        default="agentfridge", pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"
    )
    agentarts_region: str | None = None
    agentarts_timeout: float = Field(default=120, gt=0, le=600)
    # 模型配置：默认值来自环境变量，具体模型名只出现在这里。
    # 服务令牌供运行时以服务身份只读拉取生效值，与 relay 的服务凭据同形（至少 32 字符）。
    default_vision_model: str = Field(
        default="qwen3.8-flash",
        min_length=1,
        max_length=MODEL_NAME_MAX_LENGTH,
        pattern=MODEL_NAME_PATTERN,
    )
    default_chat_model: str = Field(
        default="deepseek-flash",
        min_length=1,
        max_length=MODEL_NAME_MAX_LENGTH,
        pattern=MODEL_NAME_PATTERN,
    )
    default_embedding_model: str = Field(
        default="text-embedding-v4",
        min_length=1,
        max_length=MODEL_NAME_MAX_LENGTH,
        pattern=MODEL_NAME_PATTERN,
    )
    service_model_settings_token: SecretStr | None = Field(
        default=None, min_length=32, max_length=512
    )
    model_settings_key_file: Path | None = None
    default_vision_api_base: str = ""
    default_chat_api_base: str = ""
    default_embedding_api_base: str = ""
    default_vision_api_key: SecretStr = SecretStr("")
    default_chat_api_key: SecretStr = SecretStr("")
    default_embedding_api_key: SecretStr = SecretStr("")
    # R01 媒体授权动态来源：云端运行时按 media_ref 取 {url, sha256} 的服务令牌。
    service_media_token: SecretStr | None = Field(default=None, min_length=32, max_length=512)
    # 本地 connector 下行通道（T01—T07）：与 connector 的 AF_CONNECTOR_BUSINESS_TOKEN 同值，
    # 未配置时通道拒绝服务，绝不退化成匿名访问。
    connector_business_token: SecretStr | None = Field(default=None, min_length=32, max_length=512)
    # 单家庭单冰箱 MVP：显式指定下行通道归属家庭；留空时要求库中恰好只有一个家庭。
    connector_household_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.:-]{1,64}$")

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
        if self.agentarts_enabled:
            if not self.agentarts_endpoint or not self.agentarts_region:
                raise ValueError(
                    "AF_AGENTARTS_ENDPOINT and AF_AGENTARTS_REGION are required "
                    "when AF_AGENTARTS_ENABLED=true"
                )
            endpoint = urlsplit(self.agentarts_endpoint)
            if (
                endpoint.scheme not in {"http", "https"}
                or not endpoint.hostname
                or endpoint.username
                or endpoint.password
                or endpoint.query
                or endpoint.fragment
            ):
                raise ValueError(
                    "AF_AGENTARTS_ENDPOINT must be a URL without credentials, query or fragment"
                )
            if endpoint.scheme != "https" and endpoint.hostname not in {"127.0.0.1", "localhost"}:
                raise ValueError("AgentArts requires HTTPS except for loopback development")
            if not re.fullmatch(r"[a-z0-9-]{1,32}", self.agentarts_region):
                raise ValueError("AF_AGENTARTS_REGION must be a Huawei Cloud region identifier")
        if self.env == "production" and not self.cookie_secure:
            raise ValueError("Production requires AF_COOKIE_SECURE=true")
        return self
