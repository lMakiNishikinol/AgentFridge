import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime

from pwdlib import PasswordHash
from pwdlib.exceptions import UnknownHashError

PASSWORD_HASHER = PasswordHash.recommended()


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(16)}"


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def verify_password(password: str, encoded: str) -> bool:
    try:
        return PASSWORD_HASHER.verify(password, encoded)
    except (UnknownHashError, ValueError):
        return False


@dataclass(frozen=True)
class Principal:
    user_id: str
    household_id: str
    session_id: str
    csrf_token: str
    expires_at: datetime
