from urllib.parse import urlsplit

from cryptography.fernet import Fernet
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.config import BACKEND_ROOT


class BridgeSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="AF_BRIDGE_",
        env_file=BACKEND_ROOT / ".env.bridge",
        extra="ignore",
        hide_input_in_errors=True,
    )
    relay_url: str
    installation_id: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,64}$")
    household_id: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,64}$")
    coordinator_token: SecretStr
    connector_token: SecretStr
    outbox_key: SecretStr
    poll_wait_seconds: float = Field(default=15, ge=0, le=15)
    renew_seconds: float = Field(default=3, ge=0.1, le=5)
    heartbeat_seconds: float = Field(default=10, ge=0.1, le=15)
    max_result_bytes: int = Field(default=262144, ge=2048, le=1048576)

    @model_validator(mode="after")
    def validate_bridge(self):
        url = urlsplit(self.relay_url)
        if (
            not url.hostname
            or url.path
            or url.query
            or url.fragment
            or url.username
            or url.password
        ):
            raise ValueError("Relay URL must be an origin without credentials or a path")
        if url.scheme != "https" and not (
            url.scheme == "http" and url.hostname in {"127.0.0.1", "localhost"}
        ):
            raise ValueError("Relay requires HTTPS except for loopback development")
        if (
            len(self.connector_token.get_secret_value()) < 32
            or len(self.coordinator_token.get_secret_value()) < 32
        ):
            raise ValueError("Service credentials require at least 32 characters")
        if self.connector_token == self.coordinator_token:
            raise ValueError("Coordinator and connector credentials must differ")
        try:
            Fernet(self.outbox_key.get_secret_value().encode())
        except Exception:
            raise ValueError("A valid Fernet outbox encryption key is required") from None
        return self
