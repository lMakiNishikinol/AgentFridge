"""Drain the existing edge outbox over the W04 wire contract."""

import json
import re
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

from .contract import EXTENSIONS
from .publish import Publisher, verify_packet_dir

SOURCE_FIELDS = (
    "event_id", "crop_frame_id", "captured_at", "source_frame_id", "source_width",
    "source_height", "source_sha256", "source_media_type", "source_digest_basis", "crop_xyxy",
)


class RefuseRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def drain(publisher: Publisher, base_url: str, token: str, *, limit: int) -> dict:
    parsed = urlsplit(base_url)
    is_loopback = parsed.hostname in {"127.0.0.1", "localhost", "::1"}
    if (
        (parsed.scheme != "https" and not (parsed.scheme == "http" and is_loopback))
        or not parsed.hostname or parsed.username or parsed.password or parsed.query
        or parsed.fragment or parsed.path.rstrip("/")
    ):
        raise ValueError("W04 URL must be an HTTPS origin or local loopback HTTP origin")
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token):
        raise ValueError("Set AF_EDGE_DEVICE_TOKEN to the provisioned bearer token")
    endpoint = base_url.rstrip("/") + "/api/v1/food-events"
    receipts, errors = [], []
    opener = build_opener(RefuseRedirect())
    for row in publisher.pending(limit):
        event_id = row["event_id"]
        try:
            path = publisher.events_dir / event_id
            verify_packet_dir(path)
            metadata = (path / "metadata.json").read_bytes()
            frame = json.loads(metadata)["frames"][0]
            provenance = json.loads((path / "source.json").read_bytes())
            source = json.dumps({key: provenance[key] for key in SOURCE_FIELDS}).encode()
            frame_id = frame["frame_id"]
            media_type = frame["media_type"]
            crop = (path / (frame_id + EXTENSIONS[media_type])).read_bytes()
            boundary = uuid4().hex
            body = bytearray()
            for field, data, filename, content_type in (
                ("metadata", metadata, None, "application/json"),
                ("source", source, None, "application/json"),
                ("files", crop, frame_id, media_type),
            ):
                disposition = f'Content-Disposition: form-data; name="{field}"'
                if filename is not None:
                    disposition += f'; filename="{filename}"'
                body.extend(f"--{boundary}\r\n{disposition}\r\nContent-Type: {content_type}\r\n\r\n".encode())
                body.extend(data)
                body.extend(b"\r\n")
            body.extend(f"--{boundary}--\r\n".encode())
            request = Request(endpoint, data=bytes(body), method="POST", headers={
                "Authorization": f"Bearer {token}", "Idempotency-Key": event_id,
                "Content-Type": f"multipart/form-data; boundary={boundary}",
            })
            with opener.open(request, timeout=30) as response:
                envelope = json.loads(response.read(16385))
                receipt = envelope["data"]
                if (
                    response.status != 202 or envelope.get("ok") is not True
                    or receipt["event_id"] != event_id or receipt["event_version"] != 0
                    or receipt["state"] != "queued"
                    or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,64}", receipt["task_id"])
                ):
                    raise ValueError("invalid W04 acknowledgement")
            publisher.mark_acked(event_id)
            receipts.append(receipt)
        except (OSError, ValueError, LookupError, TypeError) as exc:
            reason = f"HTTP {exc.code}" if isinstance(exc, HTTPError) else type(exc).__name__
            publisher.mark_attempt(event_id, reason)
            errors.append({"event_id": event_id, "reason": reason})
    return {"ok": not errors, "receipts": receipts, "errors": errors}
