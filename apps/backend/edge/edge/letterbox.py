"""Letterbox geometry and its inverse.

The single most common edge bug in this pipeline is treating the inference
tensor's boxes as original-frame boxes. These helpers are pure so the inverse
transform can be unit-tested without opencv or a model.
"""

from __future__ import annotations

from dataclasses import dataclass

from .types import Box


@dataclass(frozen=True, slots=True)
class Letterbox:
    scale: float
    new_width: int
    new_height: int
    pad_x: float
    pad_y: float
    source_width: int
    source_height: int
    input_size: int

    def to_source(self, box: Box) -> Box:
        """Inference-space xyxy -> source-frame pixel xyxy."""
        if self.scale <= 0:
            raise ValueError("LETTERBOX_SCALE_INVALID")
        return Box(
            (box.x1 - self.pad_x) / self.scale,
            (box.y1 - self.pad_y) / self.scale,
            (box.x2 - self.pad_x) / self.scale,
            (box.y2 - self.pad_y) / self.scale,
        )

    def to_input(self, box: Box) -> Box:
        """Source-frame pixel xyxy -> inference-space xyxy."""
        return Box(
            box.x1 * self.scale + self.pad_x,
            box.y1 * self.scale + self.pad_y,
            box.x2 * self.scale + self.pad_x,
            box.y2 * self.scale + self.pad_y,
        )


def compute(
    source_width: int,
    source_height: int,
    input_size: int,
    *,
    center: bool = True,
) -> Letterbox:
    if source_width <= 0 or source_height <= 0 or input_size <= 0:
        raise ValueError("LETTERBOX_INPUT_INVALID")
    scale = min(input_size / source_width, input_size / source_height)
    new_width = max(1, int(round(source_width * scale)))
    new_height = max(1, int(round(source_height * scale)))
    spare_w = input_size - new_width
    spare_h = input_size - new_height
    if center:
        pad_x, pad_y = spare_w / 2.0, spare_h / 2.0
    else:
        pad_x, pad_y = 0.0, 0.0
    return Letterbox(
        scale=scale,
        new_width=new_width,
        new_height=new_height,
        pad_x=pad_x,
        pad_y=pad_y,
        source_width=source_width,
        source_height=source_height,
        input_size=input_size,
    )
