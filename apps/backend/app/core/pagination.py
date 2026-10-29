import base64
import binascii
import hashlib
import json

from pydantic import Field

from app.core.errors import AppError
from app.core.protocol import DTO


class PageQuery(DTO):
    cursor: str | None = Field(default=None, max_length=1024)
    limit: int = Field(default=20, ge=1, le=100)


def cursor_scope(household_id, domain, filters):
    return hashlib.sha256(
        json.dumps([household_id, domain, filters], sort_keys=True).encode()
    ).hexdigest()


def decode_page(raw, scope):
    if raw is None:
        return None
    try:
        value = json.loads(
            base64.b64decode(raw + "=" * (-len(raw) % 4), altchars=b"-_", validate=True)
        )
        if set(value) != {"scope", "after"} or value["scope"] != scope:
            raise ValueError()
        if not isinstance(value["after"], str) or not 1 <= len(value["after"]) <= 64:
            raise ValueError()
        return value["after"]
    except (ValueError, TypeError, KeyError, binascii.Error, UnicodeDecodeError) as exc:
        raise AppError(422, "VALIDATION_ERROR", "分页 cursor 不合法或筛选条件已变化") from exc


def encode_page(after, scope):
    return (
        base64.urlsafe_b64encode(json.dumps({"scope": scope, "after": after}).encode())
        .decode()
        .rstrip("=")
    )
