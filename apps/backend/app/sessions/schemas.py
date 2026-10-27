from datetime import datetime

from pydantic import Field, SecretStr, field_validator

from app.core.protocol import DTO


class LoginInput(DTO):
    account: str = Field(min_length=1, max_length=128, strict=True)
    password: SecretStr = Field(min_length=1, max_length=512)

    @field_validator("account")
    @classmethod
    def normalize_account(cls, value: str) -> str:
        value = value.strip().casefold()
        if not value or len(value) > 128:
            raise ValueError("Invalid account")
        return value


class HouseholdSummary(DTO):
    household_id: str
    name: str


class SessionData(DTO):
    user_id: str
    household: HouseholdSummary
    csrf_token: str
    expires_at: datetime


class LogoutData(DTO):
    logged_out: bool = True
