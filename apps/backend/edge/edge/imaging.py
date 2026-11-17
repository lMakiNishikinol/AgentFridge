"""opencv/numpy helpers. Everything here is imported lazily.

Keeping all third-party imaging calls in one module means the core rules stay
importable on a machine with neither opencv nor numpy, which is exactly the
situation on a Termux box before the probe passes.
"""

from __future__ import annotations

from .geometry import crop_pixels
from .letterbox import compute
from .types import Box, Frame

PAD_VALUE = 114


def require_cv2():
    try:
        import cv2  # type: ignore[import-not-found]
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("需要 opencv（Termux: pkg install opencv；或 proot 内 pip 安装）") from exc
    return cv2


def require_numpy():
    try:
        import numpy as np  # type: ignore[import-not-found]
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("需要 numpy（Termux: pkg install python-numpy）") from exc
    return np


def decode(cv2, payload: bytes):
    np = require_numpy()
    array = cv2.imdecode(np.frombuffer(payload, dtype=np.uint8), cv2.IMREAD_COLOR)
    if array is None:
        raise ValueError("FRAME_DECODE_FAILED")
    return array


def encode(cv2, array, quality: int) -> bytes:
    ok, buffer = cv2.imencode(".jpg", array, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])
    if not ok:
        raise ValueError("FRAME_ENCODE_FAILED")
    return buffer.tobytes()


def letterbox_image(cv2, array, input_size: int, *, pad_value: int = PAD_VALUE):
    """Resize while preserving aspect ratio and pad to a square input.

    Pads are whole pixels split as ``spare // 2`` / remainder, so the returned
    ``Letterbox`` matches the image exactly and the inverse transform has no
    hidden second resize.
    """
    height, width = array.shape[:2]
    params = compute(width, height, input_size)
    resized = cv2.resize(array, (params.new_width, params.new_height), interpolation=cv2.INTER_LINEAR)
    spare_y = input_size - params.new_height
    spare_x = input_size - params.new_width
    if spare_y < 0 or spare_x < 0:
        raise ValueError("LETTERBOX_PAD_INVALID")
    top = spare_y // 2
    left = spare_x // 2
    padded = cv2.copyMakeBorder(
        resized,
        top,
        spare_y - top,
        left,
        spare_x - left,
        cv2.BORDER_CONSTANT,
        value=(pad_value, pad_value, pad_value),
    )
    return padded, params


def laplacian_variance(cv2, array) -> float:
    gray = cv2.cvtColor(array, cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


class Cv2Cropper:
    """Encode a crop from the selected source frame."""

    def crop(self, frame: Frame, box: Box, jpeg_quality: int) -> tuple[bytes, int, int]:
        cv2 = require_cv2()
        array = decode(cv2, frame.image)
        if array.shape[:2] != (frame.height, frame.width):
            raise ValueError("SOURCE_FRAME_DIMENSIONS_MISMATCH")
        x1, y1, x2, y2 = crop_pixels(box, frame.width, frame.height)
        if x2 <= x1 or y2 <= y1:
            raise ValueError("CROP_EMPTY")
        patch = array[y1:y2, x1:x2]
        payload = encode(cv2, patch, jpeg_quality)
        return payload, int(patch.shape[1]), int(patch.shape[0])
