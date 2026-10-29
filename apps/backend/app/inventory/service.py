import base64
import binascii
import json
from typing import Literal

from pydantic import Field, ValidationError
from sqlalchemy import select

from app.core.errors import AppError
from app.core.mutations import audit, mutate, require_version
from app.core.protocol import DTO
from app.core.security import new_id, utcnow
from app.inventory import repository
from app.inventory.models import FoodLot, InventoryAdjustment
from app.inventory.schemas import InventoryData, InventoryItem, InventoryQuery
from app.media.service import persist_photos, photo_urls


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


def list_inventory(
    session_factory, household_id: str, query: InventoryQuery, settings=None
) -> InventoryData:
    # Include filters in the cursor scope so a changed filter cannot silently skip rows.
    from app.core.pagination import cursor_scope, decode_page, encode_page

    scope = cursor_scope(household_id, "inventory", [query.category, query.q])
    after = decode_page(query.cursor, scope)
    with session_factory() as db:
        version, rows = repository.read_inventory(
            db, household_id, after, query.limit, query.category, query.q
        )
        if version is None:
            raise AppError(404, "NOT_FOUND", "资源不存在")
        page = rows[: query.limit]
        photos = photo_urls(db, household_id, [row.id for row in page])
        items = [lot_data(row, photos[row.id], settings) for row in page]
        next_cursor = encode_page(page[-1].id, scope) if len(rows) > query.limit else None
        return InventoryData(inventory_version=version, items=items, next_cursor=next_cursor)


def lot_data(row, urls, settings=None):
    risk = row.risk_state
    expiry_state = "unknown"
    if row.expires_at:
        remaining = (row.expires_at - utcnow()).total_seconds()
        expiry_state = (
            "expired" if remaining <= 0 else "expiring" if remaining <= 86400 else "not_due"
        )
        # Independent expiry state must not erase an existing upstream risk warning.
        if risk == "unknown" and expiry_state in {"expired", "expiring"}:
            risk = expiry_state
    days = settings.long_storage_days.get(row.category) if settings else None
    long_stored = row.long_stored
    long_storage_state = "flagged" if long_stored else "unknown"
    if days and row.stored_at is not None:
        long_stored = long_stored or (utcnow() - row.stored_at).total_seconds() >= days * 86400
        long_storage_state = "flagged" if long_stored else "within_configured_window"
    return InventoryItem(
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
        risk_state=risk,
        purchased_on=row.purchased_on,
        cooked_on=row.cooked_on,
        opened_on=row.opened_on,
        expires_at=row.expires_at,
        expiry_source=row.expiry_source,
        long_stored=long_stored,
        long_storage_state=long_storage_state,
        long_storage_days=days,
        expiry_state=expiry_state,
        storage_note=row.storage_note,
        nutrition=row.nutrition,
        photo_url=urls[0] if urls else None,
        photo_urls=urls,
        photo_state="evidence_only" if urls else "none",
    )


def correct_lot(session_factory, settings, principal, lot_id, body, photos, key):
    payload = {
        "body": body.model_dump(mode="json", exclude_unset=True),
        "photos": [p.digest for p in photos],
    }

    def apply(db, home):
        row = db.scalar(
            select(FoodLot).where(FoodLot.id == lot_id, FoodLot.household_id == home.id)
        )
        if row is None:
            raise AppError(404, "NOT_FOUND", "资源不存在")
        require_version(row.version, body.expected_version, "lot")
        urls = photo_urls(db, home.id, [row.id])[row.id]
        before = lot_data(row, urls, settings).model_dump(mode="json")
        quantity_before, unit_before = row.quantity, row.unit
        changed = body.model_dump(
            exclude_unset=True, exclude={"expected_version", "reason", "nutrition"}
        )
        if not changed and "nutrition" not in body.model_fields_set and not photos:
            raise AppError(422, "VALIDATION_ERROR", "至少提供一项修正内容或照片")
        for field, value in changed.items():
            setattr(row, field, value)
        if row.quantity is not None and not row.unit:
            raise AppError(422, "VALIDATION_ERROR", "明确数量需要单位")
        if "cooked_on" in changed:
            row.cooked_at = None
        if "opened_on" in changed:
            row.opened_at = None
        if "expires_at" in changed:
            row.expiry_source = "user_explicit" if body.expires_at else None
        if "nutrition" in body.model_fields_set:
            row.nutrition = body.nutrition.explicit().model_dump() if body.nutrition else None
        # Existing explicit risk warnings are preserved; no name-based shelf-life guesses.
        gaps = set(row.information_gaps)
        aliases = {"cooked_on": "cooked_at", "opened_on": "opened_at"}
        for field, value in changed.items():
            gap = aliases.get(field, field)
            gaps.discard(field)
            gaps.discard(gap)
            if value is None:
                gaps.add(gap)
        if "nutrition" in body.model_fields_set:
            gaps.discard("nutrition")
            if body.nutrition is None:
                gaps.add("nutrition")
        row.information_gaps = sorted(gaps)
        new_photos = persist_photos(db, settings, home.id, row.id, photos)
        urls.extend(f"/api/v1/media/{value}" for value in new_photos)
        row.version += 1
        home.inventory_version += 1
        after = lot_data(row, urls, settings).model_dump(mode="json")
        # Quantity changes are separate ledger corrections, not rewrites of a source event.
        if row.quantity != quantity_before or row.unit != unit_before:
            delta = None
            if row.unit == unit_before and row.quantity is not None and quantity_before is not None:
                delta = row.quantity - quantity_before
            db.add(
                InventoryAdjustment(
                    id=new_id("adjust"),
                    household_id=home.id,
                    lot_id=row.id,
                    actor_id=principal.user_id,
                    quantity_before=quantity_before,
                    quantity_after=row.quantity,
                    unit_before=unit_before,
                    unit_after=row.unit,
                    delta=delta,
                    reason=body.reason,
                    created_at=utcnow(),
                )
            )
        audit(db, principal, f"lot:{lot_id}", before, after, body.reason)
        return {"item": after, "inventory_version": home.inventory_version}

    return mutate(session_factory, principal, key, f"lot.correct:{lot_id}", payload, apply)
