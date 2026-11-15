"""Letterbox inverse: the bug this module exists to prevent."""

from __future__ import annotations

import pytest

from edge.letterbox import compute
from edge.types import Box


def test_landscape_source_pads_vertically():
    params = compute(1920, 1080, 416)

    assert params.new_width == 416
    assert params.new_height == pytest.approx(234, abs=1)
    assert params.pad_y == pytest.approx((416 - params.new_height) / 2)
    assert params.pad_x == 0.0


def test_portrait_source_pads_horizontally():
    params = compute(1080, 1920, 416)

    assert params.new_height == 416
    assert params.new_width < 416
    assert params.pad_x > 0


def test_roundtrip_returns_the_source_box():
    params = compute(1920, 1080, 416)
    source = Box(400.0, 200.0, 900.0, 700.0)

    recovered = params.to_source(params.to_input(source))

    assert recovered.x1 == pytest.approx(source.x1)
    assert recovered.y1 == pytest.approx(source.y1)
    assert recovered.x2 == pytest.approx(source.x2)
    assert recovered.y2 == pytest.approx(source.y2)


def test_inverse_can_exceed_the_frame_and_must_be_clamped():
    params = compute(1920, 1080, 416)
    outside = params.to_source(Box(-10, -10, 416, 416))

    assert outside.x1 < 0 or outside.y1 < 0


def test_invalid_inputs_are_rejected():
    with pytest.raises(ValueError):
        compute(0, 1080, 416)
    params = compute(100, 100, 64)
    with pytest.raises(ValueError):
        type(params)(0.0, 64, 64, 0.0, 0.0, 100, 100, 64).to_source(Box(0, 0, 10, 10))
