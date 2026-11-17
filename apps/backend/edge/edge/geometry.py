"""Zone geometry and box arithmetic helpers (pure)."""

from __future__ import annotations

import math

from .types import Box, Zone


def zone_of(
    center_y_norm: float,
    *,
    gate_top_norm: float,
    gate_bottom_norm: float,
    invert: bool = False,
) -> Zone:
    """Map a normalized vertical position onto outside/gate/inside.

    ``invert`` flips the mapping for a mirrored mount (camera looking at the
    door from the inside). Horizontal-ish band, no polygon support in v1.
    """
    if center_y_norm < gate_top_norm:
        zone: Zone = "outside"
    elif center_y_norm > gate_bottom_norm:
        zone = "inside"
    else:
        zone = "gate"
    if invert:
        return {"outside": "inside", "inside": "outside", "gate": "gate"}[zone]  # type: ignore[return-value]
    return zone


def direction_for(origin: Zone, target: Zone, *, invert: bool = False) -> str:
    """outside→inside is ``in``; the reverse is ``out``. Gate is never an end."""
    if origin == target or "gate" in (origin, target):
        return "ambiguous"
    moving_in = origin == "outside" and target == "inside"
    if invert:
        moving_in = not moving_in
    return "in" if moving_in else "out"


def crop_box(
    detection: Box,
    *,
    frame_width: int,
    frame_height: int,
    pad_ratio: float = 0.12,
    min_side: float = 128.0,
) -> Box:
    """Padded, clamped crop box with a minimum side so clouds are never sent."""
    return detection.pad(pad_ratio).ensure_min_side(min_side, frame_width, frame_height)


def crop_pixels(box: Box, width: int, height: int) -> tuple[int, int, int, int]:
    box = box.clamp(width, height)
    return math.floor(box.x1), math.floor(box.y1), math.ceil(box.x2), math.ceil(box.y2)


def margin_norm(detection: Box, frame_width: int, frame_height: int) -> float:
    """Distance from the box to the nearest frame edge, normalized by the short side."""
    if frame_width <= 0 or frame_height <= 0:
        return 0.0
    short = float(min(frame_width, frame_height))
    gaps = (
        detection.x1,
        detection.y1,
        frame_width - detection.x2,
        frame_height - detection.y2,
    )
    return max(0.0, min(gaps) / short)
