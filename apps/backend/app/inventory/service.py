import base64
import binascii
import json
from typing import Literal

from pydantic import Field, ValidationError

from app.core.errors import AppError
from app.core.protocol import DTO
from app.inventory import repository
from app.inventory.schemas import InventoryData, InventoryItem, InventoryQuery


class Cursor(DTO):
    version: Literal[1] = 1
    household_id: str = Field(min_length=1, max_length=64)
    after: str = Field(min_length=1, max_length=64)


def encode_cursor(household_id: str, after: str) -> str:
    data = Cursor(household_id=household_id, after=after).model_dump_json().encode()
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def decode_cursor(raw: str | None, household_id: str) -> str | None:
    if raw is None:
        return None
    try:
        if len(raw) > 512:
            raise ValueError("Cursor too long")
        payload = base64.b64decode(raw + "=" * (-len(raw) % 4), altchars=b"-_", validate=True)
        cursor = Cursor.model_validate(json.loads(payload))
        if cursor.household_id != household_id:
            raise ValueError("Wrong scope")
        return cursor.after
    except (ValueError, ValidationError, binascii.Error, UnicodeDecodeError) as exc:
        raise AppError(422, "VALIDATION_ERROR", "分页 cursor 不合法") from exc


def list_inventory(session_factory, household_id: str, query: InventoryQuery) -> InventoryData:
    after = decode_cursor(query.cursor, household_id)
    with session_factory() as db:
        version, rows = repository.read_inventory(db, household_id, after, query.limit)
        if version is None:
            raise AppError(404, "NOT_FOUND", "资源不存在")
        page = rows[: query.limit]
        items = [
            InventoryItem(
                lot_id=row.id,
                name=row.name,
                category=row.category,
                quantity=row.quantity,
                unit=row.unit,
                stored_at=row.stored_at,
                cooked_at=row.cooked_at,
                opened_at=row.opened_at,
                version=row.version,
                information_gaps=row.information_gaps,
                risk_state=row.risk_state,
            )
            for row in page
        ]
        next_cursor = encode_cursor(household_id, page[-1].id) if len(rows) > query.limit else None
        return InventoryData(inventory_version=version, items=items, next_cursor=next_cursor)
