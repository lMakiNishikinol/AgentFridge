"""Private local-development media adapter. Production OBS is not simulated."""

import hashlib
import io
import warnings
from dataclasses import dataclass

from PIL import Image, UnidentifiedImageError
from sqlalchemy import select

from app.core.errors import AppError
from app.core.security import new_id
from app.devices.models import ReceivedEdgeEvent
from app.media.models import EdgeEventMedia, LotPhoto

MAX_PHOTO_BYTES = 5 * 1024 * 1024
MEDIA_TYPES = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}


@dataclass(frozen=True)
class Photo:
    body: bytes
    media_type: str
    digest: str


def verify_photo(body, claimed_type):
    if len(body) > MAX_PHOTO_BYTES:
        raise AppError(413, "VALIDATION_ERROR", "每张图片最多 5MB")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(body), formats=list(MEDIA_TYPES)) as im:
                actual = MEDIA_TYPES.get(im.format)
                if actual != claimed_type or im.width * im.height > 24_000_000:
                    raise ValueError()
                if getattr(im, "n_frames", 1) != 1:
                    raise ValueError()
                im.verify()
            with Image.open(io.BytesIO(body), formats=list(MEDIA_TYPES)) as im:
                im.load()
    except (
        OSError,
        ValueError,
        SyntaxError,
        UnidentifiedImageError,
        Image.DecompressionBombWarning,
        Image.DecompressionBombError,
    ) as exc:
        raise AppError(415, "VALIDATION_ERROR", "图片格式、内容或像素尺寸不受支持") from exc
    return Photo(body, actual, hashlib.sha256(body).hexdigest())


def persist_photos(db, settings, household_id, lot_id, photos):
    if photos and settings.env == "production":
        raise AppError(503, "UPSTREAM_UNAVAILABLE", "生产图片存储尚未配置 OBS")
    ids = []
    for photo in photos:
        photo_id = new_id("photo")
        settings.local_media_dir.mkdir(parents=True, exist_ok=True)
        # Opaque server filenames only. On rollback an unreferenced private file may remain.
        with (settings.local_media_dir / photo_id).open("xb") as output:
            output.write(photo.body)
        db.add(
            LotPhoto(
                id=photo_id,
                household_id=household_id,
                lot_id=lot_id,
                media_type=photo.media_type,
                digest=photo.digest,
            )
        )
        ids.append(photo_id)
    db.flush()
    return ids


def photo_urls(db, household_id, lot_ids):
    result = {value: [] for value in lot_ids}
    if lot_ids:
        rows = db.scalars(
            select(LotPhoto)
            .where(LotPhoto.household_id == household_id, LotPhoto.lot_id.in_(lot_ids))
            .order_by(LotPhoto.created_at, LotPhoto.id)
        ).all()
        for row in rows:
            result[row.lot_id].append(f"/api/v1/media/{row.id}")
    return result


def read_photo(session_factory, settings, household_id, photo_id):
    with session_factory() as db:
        media = db.scalar(
            select(EdgeEventMedia).where(
                EdgeEventMedia.id == photo_id, EdgeEventMedia.household_id == household_id
            )
        )
        if media is not None:
            # 媒体记录只存引用与摘要，字节唯一副本在设备事件回执里。
            event = db.get(ReceivedEdgeEvent, media.receipt_id)
            if event is None or event.household_id != household_id:
                raise AppError(404, "NOT_FOUND", "资源不存在")
            return event.crop, media.media_type
        if photo_id.startswith("edge_"):
            event = db.scalar(
                select(ReceivedEdgeEvent).where(
                    ReceivedEdgeEvent.id == photo_id,
                    ReceivedEdgeEvent.household_id == household_id,
                )
            )
            if event is not None:
                return event.crop, event.manifest["frames"][0]["media_type"]
            raise AppError(404, "NOT_FOUND", "资源不存在")
        row = db.scalar(
            select(LotPhoto).where(LotPhoto.id == photo_id, LotPhoto.household_id == household_id)
        )
        if row is None:
            raise AppError(404, "NOT_FOUND", "资源不存在")
        if settings.env == "production":
            raise AppError(503, "UPSTREAM_UNAVAILABLE", "生产图片存储尚未配置 OBS")
        # IDs are generated locally and must remain a filename even after DB imports.
        if not row.id.startswith("photo_") or any(x in row.id for x in ("/", "\\", ".")):
            raise AppError(404, "NOT_FOUND", "资源不存在")
        try:
            return (settings.local_media_dir / row.id).read_bytes(), row.media_type
        except FileNotFoundError as exc:
            raise AppError(404, "NOT_FOUND", "图片暂不可用") from exc
