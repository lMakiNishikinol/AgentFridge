"""Synthetic image bytes for self-tests and contract negatives.

``make_png`` produces a genuinely decodable PNG (zlib IDAT), so a self-test
packet is byte-valid for any strict receiver. ``make_jpeg``/``make_webp`` only
build *headers* that satisfy the header sniffer; they are for negative and
geometry tests, never for claiming a real photo was validated.
"""

from __future__ import annotations

import random
import struct
import zlib
from dataclasses import dataclass


def _png_chunk(tag: bytes, payload: bytes) -> bytes:
    return (
        struct.pack(">I", len(payload))
        + tag
        + payload
        + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)
    )


def make_png(width: int, height: int, *, rgb: tuple[int, int, int] = (180, 40, 40)) -> bytes:
    if width <= 0 or height <= 0:
        raise ValueError("PNG_SIZE_INVALID")
    row = bytes((0,)) + bytes(rgb) * width
    raw = row * height
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", header)
        + _png_chunk(b"IDAT", zlib.compress(raw, 6))
        + _png_chunk(b"IEND", b"")
    )


def make_noisy_png(width: int, height: int, *, seed: int = 1) -> bytes:
    """Incompressible PNG: for capacity tests that need realistic byte sizes."""
    if width <= 0 or height <= 0:
        raise ValueError("PNG_SIZE_INVALID")
    rng = random.Random(seed)
    rows = [bytes((0,)) + rng.randbytes(width * 3) for _ in range(height)]
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", header)
        + _png_chunk(b"IDAT", zlib.compress(b"".join(rows), 1))
        + _png_chunk(b"IEND", b"")
    )


def make_jpeg(width: int, height: int) -> bytes:
    """Minimal JPEG container: SOI + APP0 + SOF0 + EOI (header-only, not decodable)."""
    if width <= 0 or height <= 0:
        raise ValueError("JPEG_SIZE_INVALID")
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sof0 = (
        b"\xff\xc0"
        + struct.pack(">H", 17)
        + bytes((8,))
        + struct.pack(">HH", height, width)
        + bytes((3, 1, 0x22, 0, 2, 0x11, 1, 3, 0x11, 1))
    )
    return b"\xff\xd8" + app0 + sof0 + b"\xff\xd9"


@dataclass
class SyntheticCropper:
    """Cropper stand-in: produces a real PNG for the requested box size."""

    media_type: str = "image/png"

    def crop(self, frame, box, jpeg_quality: int) -> tuple[bytes, int, int]:
        width = max(1, int(round(box.width)))
        height = max(1, int(round(box.height)))
        return make_png(width, height), width, height

    def origin(self, frame) -> tuple[bytes, int, int]:
        return frame.image, frame.width, frame.height


def make_webp_vp8l(width: int, height: int) -> bytes:
    """RIFF/WEBP container with a VP8L header carrying the dimensions."""
    if not (0 < width <= 16384 and 0 < height <= 16384):
        raise ValueError("WEBP_SIZE_INVALID")
    bits = ((width - 1) & 0x3FFF) | (((height - 1) & 0x3FFF) << 14)
    payload = b"\x2f" + struct.pack("<I", bits) + b"\x00\x00\x00\x00"
    chunk = b"VP8L" + struct.pack("<I", len(payload)) + payload
    riff = b"WEBP" + chunk
    return b"RIFF" + struct.pack("<I", len(riff)) + riff
