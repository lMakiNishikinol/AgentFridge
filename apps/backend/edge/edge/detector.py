"""YOLO (ONNX) detector.

The detector is the only place that knows about tensors. Two invariants:
  * letterbox parameters are recorded and inverted, never guessed;
  * low-confidence detections (``low_confidence``) are kept for the tracker's
    second association stage instead of being discarded at the threshold.
"""

from __future__ import annotations

from dataclasses import dataclass

from .imaging import decode, encode, letterbox_image, require_cv2, require_numpy
from .types import Box, Detection, Frame, iou


@dataclass
class YoloOnnxDetector:
    model_path: str
    input_size: int = 416
    confidence: float = 0.25
    low_confidence: float = 0.10
    iou: float = 0.45
    threads: int = 2
    labels: tuple[str, ...] = ()
    person_class_ids: tuple[int, ...] = (0,)

    def __post_init__(self) -> None:
        cv2 = require_cv2()
        self._cv2 = cv2
        self._net = cv2.dnn.readNetFromONNX(self.model_path)
        self._net.setPreferableBackend(cv2.dnn.DNN_BACKEND_OPENCV)
        self._net.setPreferableTarget(cv2.dnn.DNN_TARGET_CPU)
        try:
            self._net.setNumThreads(int(self.threads))
        except Exception:  # noqa: BLE001 - older builds ignore it
            pass

    @property
    def version(self) -> str:
        stem = self.model_path.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
        return f"{stem}-{self.input_size}-roi2"

    def detect(self, frame: Frame) -> list[Detection]:
        cv2 = self._cv2
        np = require_numpy()
        image = decode(cv2, frame.image)
        padded, letterbox = letterbox_image(cv2, image, self.input_size)
        blob = cv2.dnn.blobFromImage(
            padded, 1.0 / 255.0, (self.input_size, self.input_size),
            swapRB=True, crop=False,
        )
        self._net.setInput(blob)
        output = self._net.forward()
        predictions = output[0]
        if predictions.shape[0] < predictions.shape[1]:
            predictions = predictions.T

        boxes_xywh: list[list[float]] = []
        scores: list[float] = []
        class_ids: list[int] = []
        for row in predictions:
            if row.shape[0] < 6:
                continue
            class_scores = row[4:]
            class_id = int(np.argmax(class_scores))
            score = float(class_scores[class_id])
            if score < self.low_confidence:
                continue
            cx, cy, width, height = (float(row[0]), float(row[1]), float(row[2]), float(row[3]))
            boxes_xywh.append([cx - width / 2.0, cy - height / 2.0, width, height])
            scores.append(score)
            class_ids.append(class_id)

        if not boxes_xywh:
            return []

        # Class-aware NMS: neighbours of different classes must not suppress each
        # other, and the threshold is the LOW one so the tracker keeps its second
        # association stage. The high threshold is applied in Pipeline.step.
        detections: list[Detection] = []
        for class_id in sorted(set(class_ids)):
            group = [index for index, value in enumerate(class_ids) if value == class_id]
            group_boxes = [boxes_xywh[index] for index in group]
            group_scores = [scores[index] for index in group]
            keep = cv2.dnn.NMSBoxes(group_boxes, group_scores, self.low_confidence, self.iou)
            for position in (int(value) for value in np.array(keep).flatten()) if len(keep) else []:
                index = group[position]
                x, y, width, height = boxes_xywh[index]
                in_input = Box(x, y, x + width, y + height)
                source_box = letterbox.to_source(in_input).clamp(frame.width, frame.height)
                if not source_box.is_valid:
                    continue
                label = self.labels[class_id] if class_id < len(self.labels) else None
                detections.append(
                    Detection(
                        box=source_box,
                        confidence=scores[index],
                        class_id=class_id,
                        label=label,
                    )
                )
        return detections

    def detect_motion(self, frame: Frame, regions: tuple[Box, ...]) -> list[Detection]:
        """Refine at most two compact moving regions at native crop resolution.

        The whole-frame model remains responsible for context. Region proposals
        come exclusively from foreground pixels, never a food label or test plan.
        Coordinates are translated back before class-aware/cross-class merging.
        """
        from dataclasses import replace
        from math import ceil, floor

        detections = self.detect(frame)
        self.last_roi_errors = []
        area = frame.width * frame.height
        compact = sorted((box for box in regions if .004 <= box.area/area <= .4),
                         key=lambda box: box.area, reverse=True)
        if not compact:
            return detections
        image = decode(self._cv2, frame.image)
        selected = []
        for box in compact:
            if any(iou(box, used) > .5 for used in selected):
                continue
            selected.append(box)
            if len(selected) == 2:
                break
        for box in selected:
            try:
                box = box.pad(.3).ensure_min_side(160, frame.width, frame.height)
                x0, y0, x1, y1 = floor(box.x1), floor(box.y1), ceil(box.x2), ceil(box.y2)
                sample = replace(frame, width=x1-x0, height=y1-y0,
                                 image=encode(self._cv2, image[y0:y1,x0:x1],95), detections=())
                for item in self.detect(sample):
                    mapped = Box(item.box.x1+x0,item.box.y1+y0,item.box.x2+x0,item.box.y2+y0)
                    detections.append(replace(item, box=mapped))
            except Exception as exc:  # noqa: BLE001 - refinement cannot discard the full frame
                self.last_roi_errors.append(type(exc).__name__)
        from .pipeline import _merge_overlaps

        people = [item for item in detections if item.class_id in self.person_class_ids]
        objects = [item for item in detections if item.class_id not in self.person_class_ids]
        merged, _ = _merge_overlaps(objects, self.iou)
        return [*people, *merged]


class NullDetector:
    """Detector stand-in for motion-only runs and for tests."""

    version = "null-detector"

    def detect(self, frame: Frame) -> list[Detection]:
        return []
