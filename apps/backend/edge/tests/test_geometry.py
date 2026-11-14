"""Geometry: zone mapping, crop boxes, IoU and normalization."""

from __future__ import annotations

import pytest

from edge.geometry import crop_box, direction_for, margin_norm, zone_of
from edge.types import Box, intersection_ratio, iou


def test_zone_bands_include_their_boundaries():
    kwargs = dict(gate_top_norm=0.4, gate_bottom_norm=0.6)

    assert zone_of(0.0, **kwargs) == "outside"
    assert zone_of(0.39, **kwargs) == "outside"
    assert zone_of(0.4, **kwargs) == "gate"
    assert zone_of(0.5, **kwargs) == "gate"
    assert zone_of(0.6, **kwargs) == "gate"
    assert zone_of(0.61, **kwargs) == "inside"
    assert zone_of(1.0, **kwargs) == "inside"


def test_invert_swaps_the_two_sides_only():
    kwargs = dict(gate_top_norm=0.4, gate_bottom_norm=0.6, invert=True)

    assert zone_of(0.1, **kwargs) == "inside"
    assert zone_of(0.9, **kwargs) == "outside"
    assert zone_of(0.5, **kwargs) == "gate"


def test_direction_helper():
    assert direction_for("outside", "inside") == "in"
    assert direction_for("inside", "outside") == "out"
    assert direction_for("outside", "gate") == "ambiguous"
    assert direction_for("inside", "inside") == "ambiguous"
    assert direction_for("outside", "inside", invert=True) == "out"


def test_crop_box_pads_clamps_and_enforces_min_side():
    box = Box(10, 10, 20, 20)
    crop = crop_box(box, frame_width=100, frame_height=100, pad_ratio=0.2, min_side=30)

    assert crop.width >= 30 and crop.height >= 30
    assert crop.x1 >= 0 and crop.y1 >= 0 and crop.x2 <= 100 and crop.y2 <= 100

    edge = crop_box(Box(0, 0, 10, 10), frame_width=100, frame_height=100, min_side=40)
    assert edge.x1 >= 0 and edge.y1 >= 0


def test_margin_norm_is_zero_on_the_border():
    assert margin_norm(Box(0, 0, 10, 10), 100, 100) == 0.0
    assert margin_norm(Box(40, 40, 60, 60), 100, 100) == pytest.approx(0.4)


def test_box_helpers():
    box = Box(10, 20, 30, 60)

    assert box.width == 20 and box.height == 40 and box.area == 800
    assert box.center == (20.0, 40.0)
    assert box.normalized(100, 200) == {"x1": 0.1, "y1": 0.1, "x2": 0.3, "y2": 0.3}
    assert Box(-5, -5, 120, 130).clamp(100, 100) == Box(0, 0, 100, 100)
    assert box.pad(0).as_tuple() == box.as_tuple()


def test_iou_and_intersection_ratio():
    a = Box(0, 0, 10, 10)
    b = Box(5, 0, 15, 10)

    assert iou(a, b) == pytest.approx(1 / 3)
    assert iou(a, Box(20, 20, 30, 30)) == 0.0
    assert intersection_ratio(Box(0, 0, 10, 10), Box(0, 0, 100, 100)) == 1.0
    assert intersection_ratio(Box(0, 0, 10, 10), Box(5, 5, 6, 6)) == pytest.approx(0.01)
