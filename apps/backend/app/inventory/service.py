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
            select(FoodLot).where(
                FoodLot.id == lot_id, FoodLot.household_id == home.id, FoodLot.removed_at.is_(None)
            )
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


def remove_lot(session_factory, principal, lot_id, body, key):
    def apply(db, home):
        row = db.scalar(
            select(FoodLot).where(FoodLot.id == lot_id, FoodLot.household_id == home.id)
        )
        if row is None:
            raise AppError(404, "NOT_FOUND", "食物不存在")
        require_version(row.version, body.expected_version, "lot")
        if row.removed_at is not None:
            raise AppError(409, "INVALID_STATE", "食物已移出库存")
        before = {
            "quantity": str(row.quantity) if row.quantity is not None else None,
            "version": row.version,
        }
        now = utcnow()
        db.add(
            InventoryAdjustment(
                id=new_id("adjust"),
                household_id=home.id,
                lot_id=row.id,
                actor_id=principal.user_id,
                quantity_before=row.quantity,
                quantity_after=0,
                unit_before=row.unit,
                unit_after=row.unit,
                delta=-row.quantity if row.quantity is not None else None,
                reason=body.reason,
                created_at=now,
            )
        )
        row.removed_at = now
        row.quantity = 0
        row.version += 1
        home.inventory_version += 1
        result = {"id": row.id, "removed": True, "inventory_version": home.inventory_version}
        audit(db, principal, f"lot:{lot_id}", before, result, body.reason)
        return result

    return mutate(
        session_factory, principal, key, f"lot.remove:{lot_id}", body.model_dump(mode="json"), apply
    )


def check_recipe_option(lots, option, now):
    """只检查一项方案当前可确认的批次、期限和份量，不扣库存。"""
    from decimal import Decimal

    ingredients = (
        option["ingredients"]
        if isinstance(option, dict)
        else [item.model_dump() for item in option.ingredients]
    )
    remaining = {lot.id: lot.quantity for lot in lots}
    seasoning = {
        "盐", "食盐", "食用油", "油", "生抽", "老抽", "糖", "白糖", "醋",
        "料酒", "淀粉", "胡椒粉", "蚝油", "香油", "鸡精", "味精",
    }
    seasoning_terms = ("盐", "油", "生抽", "老抽", "糖", "醋", "料酒", "淀粉",
                       "胡椒", "蚝油", "香油", "鸡精", "味精")
    for item in sorted(ingredients, key=lambda value: value.get("lot_id") is None):
        name = item.get("name") or ""
        if name in seasoning or any(term in name for term in seasoning_terms):
            # 常备调味品不参与库存校验，否则任何菜谱都会被判缺盐/缺油。
            continue
        lot_id = item.get("lot_id")
        matches = [
            lot
            for lot in lots
            if (
                (lot.id == lot_id)
                if lot_id
                else (
                    lot.name == item["name"]
                    or (
                        len(item["name"]) >= 2
                        and (item["name"] in lot.name or lot.name in item["name"])
                    )
                )
            )
        ]
        if not matches:
            raise AppError(
                409,
                "INVENTORY_LOT_UNKNOWN" if lot_id else "INGREDIENT_UNAVAILABLE",
                f"库存暂无食材：{item['name']}",
            )
        usable = [lot for lot in matches if not lot.expires_at or lot.expires_at > now]
        if not usable:
            raise AppError(409, "INGREDIENT_EXPIRED", f"食材已过期：{item['name']}")
        if item.get("quantity") is None:
            continue
        needed = Decimal(item["quantity"])
        for lot in sorted(
            usable, key=lambda value: (value.expires_at is None, value.expires_at or now)
        ):
            if lot.unit != item.get("unit") or remaining[lot.id] is None:
                continue
            used = min(remaining[lot.id], needed)
            remaining[lot.id] -= used
            needed -= used
            if needed == 0:
                break
        if needed:
            raise AppError(409, "INSUFFICIENT_STOCK", f"{item['name']}的可确认库存不足")
