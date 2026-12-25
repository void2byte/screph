"""Convert a YOLO segmentation result to masks and individual object records."""

from __future__ import annotations

import cv2
import numpy as np

from .detection_records import MAX_DETECTIONS, copy_detection_records


def segmentation_instances(result, shape, pick_strategy):
    height, width = shape[:2]
    empty_mask = np.zeros((height, width), dtype=np.uint8)
    empty = {"objects": 0, "classes": 0, "class_names": [],
             "instance_contours": [], "detections": []}
    if pick_strategy not in {"all", "center", "largest"}:
        raise ValueError("Unknown YOLO object selection strategy.")
    if result.masks is None or len(result.masks) == 0:
        if result.boxes is not None and len(result.boxes.xyxy) > 0:
            raise ValueError("YOLO returned boxes without segmentation masks.")
        return empty_mask, empty
    if result.boxes is None:
        raise ValueError("YOLO segmentation masks have no object boxes.")
    masks = result.masks.data.cpu().numpy()
    boxes = result.boxes.xyxy.cpu().numpy()
    classes = result.boxes.cls.cpu().numpy()
    scores = result.boxes.conf.cpu().numpy()
    count = len(masks)
    if (masks.ndim != 3 or not all(masks.shape) or count > MAX_DETECTIONS
            or boxes.shape != (count, 4) or classes.shape != (count,) or scores.shape != (count,)):
        raise ValueError("YOLO masks, boxes, classes and scores must describe the same objects.")
    if not all(np.isfinite(values).all() for values in (masks, boxes, classes, scores)):
        raise ValueError("YOLO returned non-finite object data.")
    if np.any(classes < 0) or np.any(classes != np.floor(classes)):
        raise ValueError("YOLO class IDs must be nonnegative integers.")
    names = getattr(result, "names", {})
    records = []
    for index in range(count):
        class_id = int(classes[index])
        if isinstance(names, dict):
            label = names.get(class_id, f"class_{class_id}")
        elif isinstance(names, (list, tuple)) and class_id < len(names):
            label = names[class_id]
        else:
            label = f"class_{class_id}"
        records.append({"id": f"yolo:{index}", "class_id": class_id, "label": label,
                        "score": float(scores[index]), "bbox": boxes[index].tolist(), "bbox_format": "xyxy"})
    records = copy_detection_records(records)
    indices = list(range(count))
    if pick_strategy == "center":
        centers = (boxes[:, :2] + boxes[:, 2:]) / 2
        indices = [int(np.argmin(np.sum((centers - [width / 2, height / 2]) ** 2, axis=1)))]
    elif pick_strategy == "largest":
        indices = [int(np.argmax((boxes[:, 2] - boxes[:, 0]) * (boxes[:, 3] - boxes[:, 1])))]
    selected = [records[index] for index in indices]
    combined = empty_mask
    instance_contours = []
    for index in indices:
        resized = cv2.resize(masks[index].astype(np.float32), (width, height), interpolation=cv2.INTER_LINEAR)
        binary = (resized > 0.5).astype(np.uint8) * 255
        combined = np.maximum(combined, binary)
        contours, _ = cv2.findContours(binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if contours:
            instance_contours.extend([max(contours, key=cv2.contourArea)] if pick_strategy == "all" else contours)
    selected_classes = sorted({record["class_id"] for record in selected})
    class_labels = {record["class_id"]: record["label"] for record in selected}
    return combined, {"objects": len(selected), "classes": len(selected_classes),
                      "class_names": [class_labels[key] for key in selected_classes],
                      "instance_contours": instance_contours, "detections": selected}
