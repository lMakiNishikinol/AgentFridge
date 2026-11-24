from edge.candidates import explain_motion
from edge.types import Box, Detection


def test_containment_threshold_is_respected_independently_of_iou():
    detection = Detection(box=Box(0, 0, 10, 10), confidence=0.8)
    motion = (Box(4, 0, 104, 100),)
    assert explain_motion(detection, motion, containment_threshold=0.5)
    assert not explain_motion(detection, motion, containment_threshold=0.7)
