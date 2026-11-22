"""Real pixel correspondences must bridge detector gaps without inventing objects."""

from datetime import timedelta

import pytest
from edge.flow import SparseObjectFlow
from edge.imaging import encode
from edge.motion import Mog2Motion
from edge.types import Box, Detection, Frame
from support import BASE

cv2 = pytest.importorskip("cv2")
np = pytest.importorskip("numpy")


def image_at(tick, *, shift=0, gain=1, visible=True):
    rng = np.random.default_rng(42)
    image = np.full((180, 320, 3), 70, dtype=np.uint8)
    if visible:
        image[50 + shift : 100 + shift, 100:150] = rng.integers(
            20, 230, (50, 50, 3), dtype=np.uint8
        )
    return Frame(
        f"f_{tick}",
        BASE + timedelta(seconds=tick / 12),
        320,
        180,
        encode(cv2, cv2.convertScaleAbs(image, alpha=gain), 95),
    )


def test_flow_bridges_real_motion_and_exposure_without_another_detection():
    flow = SparseObjectFlow()
    seed = Detection(Box(100, 50, 150, 100), confidence=0.8, class_id=47)
    assert flow.update(image_at(0), [seed]) == [seed]
    result = flow.update(image_at(1, shift=8, gain=0.7), [])
    assert len(result) == 1
    assert result[0].origin == "flow"
    assert result[0].box.center[1] == pytest.approx(83, abs=2)
    assert result[0].class_id == 47


def test_flow_cannot_start_objects_or_follow_a_person_or_cross_a_stream_gap():
    flow = SparseObjectFlow()
    assert flow.update(image_at(0), []) == []
    person = Detection(Box(100, 50, 150, 100), confidence=0.8, class_id=0)
    flow.update(image_at(1), [person])
    assert flow.update(image_at(2, shift=8), []) == []
    seed = Detection(Box(100, 50, 150, 100), confidence=0.8, class_id=47)
    flow.update(image_at(3), [seed])
    assert flow.update(image_at(24, shift=40), []) == []


def test_flow_drops_an_object_when_pixels_disappear():
    flow = SparseObjectFlow()
    flow.update(image_at(0), [Detection(Box(100, 50, 150, 100), confidence=0.8, class_id=47)])
    assert flow.update(image_at(1, visible=False), []) == []


def test_continuous_rotation_does_not_inflate_the_box_or_move_its_center():
    image = np.full((180, 320, 3), 70, dtype=np.uint8)
    image[45:105, 95:155] = np.random.default_rng(8).integers(20, 230, (60, 60, 3), dtype=np.uint8)
    flow = SparseObjectFlow()
    seed = Detection(Box(95, 45, 155, 105), confidence=0.8, class_id=47)
    widths = []
    for tick in range(10):
        transform = cv2.getRotationMatrix2D((125, 75), tick * 10, 1)
        rotated = cv2.warpAffine(image, transform, (320, 180), borderValue=(70, 70, 70))
        frame = Frame(
            f"rotation_{tick}",
            BASE + timedelta(seconds=tick / 12),
            320,
            180,
            encode(cv2, rotated, 95),
        )
        result = flow.update(frame, [seed] if tick == 0 else [])
        assert len(result) == 1
        widths.append(result[0].box.width)
        assert result[0].box.center == pytest.approx((125, 75), abs=2)
    assert max(widths) < 95
    assert widths[-1] == pytest.approx(60, abs=5)


def test_exposure_ramp_alone_does_not_generate_foreground_boxes():
    motion = Mog2Motion(thumb_width=320, thumb_height=180)
    for tick in range(40):
        boxes = motion.boxes(image_at(tick, gain=0.6 + 0.6 * tick / 39, visible=False))
        if tick > 3:
            assert boxes == []
