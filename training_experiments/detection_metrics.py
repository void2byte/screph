"""Pure detection metric protocol shared by validation and final evaluation."""

from __future__ import annotations


IOU_THRESHOLDS = tuple(round(0.5 + index * 0.05, 2) for index in range(10))
PREDICTION_SCORE_FLOOR = 0.05
MAX_DETECTIONS_PER_IMAGE = 100


def _box_iou(left: list[float], right: list[float]) -> float:
    x1 = max(left[0], right[0])
    y1 = max(left[1], right[1])
    x2 = min(left[2], right[2])
    y2 = min(left[3], right[3])
    intersection = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    left_area = max(0.0, left[2] - left[0]) * max(0.0, left[3] - left[1])
    right_area = max(0.0, right[2] - right[0]) * max(0.0, right[3] - right[1])
    union = left_area + right_area - intersection
    return 0.0 if union <= 0.0 else intersection / union


def _average_precision(recalls: list[float], precisions: list[float]) -> float:
    if not recalls:
        return 0.0
    return (
        sum(
            max(
                (
                    precision
                    for recall, precision in zip(recalls, precisions)
                    if recall >= level
                ),
                default=0.0,
            )
            for level in (index / 100.0 for index in range(101))
        )
        / 101.0
    )


def _evaluate_at_iou(predictions, targets, class_count: int, threshold: float):
    per_class = []
    sample_errors = {
        sample_id: {"missed_objects": 0, "false_positive_objects": 0}
        for sample_id in targets
    }
    for class_index in range(class_count):
        label = class_index + 1
        truth_by_sample = {
            sample_id: [
                box
                for box, truth_label in zip(target["boxes"], target["labels"])
                if truth_label == label
            ]
            for sample_id, target in targets.items()
        }
        total_truth = sum(len(items) for items in truth_by_sample.values())
        candidates = sorted(
            (
                (score, sample_id, box)
                for sample_id, prediction in predictions.items()
                for box, predicted_label, score in zip(
                    prediction["boxes"],
                    prediction["labels"],
                    prediction["scores"],
                )
                if predicted_label == label
            ),
            key=lambda item: (-item[0], item[1]),
        )
        matched = {sample_id: set() for sample_id in truth_by_sample}
        true_positive = []
        false_positive = []
        for _score, sample_id, predicted_box in candidates:
            truths = truth_by_sample[sample_id]
            best_index = -1
            best_iou = -1.0
            for index, truth_box in enumerate(truths):
                if index in matched[sample_id]:
                    continue
                iou = _box_iou(predicted_box, truth_box)
                if iou > best_iou:
                    best_iou = iou
                    best_index = index
            hit = best_index >= 0 and best_iou >= threshold
            true_positive.append(1 if hit else 0)
            false_positive.append(0 if hit else 1)
            if hit:
                matched[sample_id].add(best_index)
            elif threshold == 0.5:
                sample_errors[sample_id]["false_positive_objects"] += 1
        if threshold == 0.5:
            for sample_id, truths in truth_by_sample.items():
                sample_errors[sample_id]["missed_objects"] += len(truths) - len(
                    matched[sample_id]
                )
        cumulative_tp = 0
        cumulative_fp = 0
        recalls: list[float] = []
        precisions: list[float] = []
        for true_positive_item, false_positive_item in zip(
            true_positive,
            false_positive,
        ):
            cumulative_tp += true_positive_item
            cumulative_fp += false_positive_item
            recalls.append(cumulative_tp / max(1, total_truth))
            precisions.append(cumulative_tp / max(1, cumulative_tp + cumulative_fp))
        per_class.append(
            {
                "class_index": class_index,
                "ap": _average_precision(recalls, precisions),
                "precision": precisions[-1] if precisions else 0.0,
                "recall": recalls[-1] if recalls else 0.0,
                "support": total_truth,
            }
        )
    return per_class, sample_errors


def evaluate_detection(predictions, targets, class_names):
    filtered_predictions = {}
    for sample_id, prediction in predictions.items():
        detections = sorted(
            (
                (float(score), box, int(label))
                for box, label, score in zip(
                    prediction["boxes"],
                    prediction["labels"],
                    prediction["scores"],
                )
                if float(score) >= PREDICTION_SCORE_FLOOR
            ),
            key=lambda item: -item[0],
        )[:MAX_DETECTIONS_PER_IMAGE]
        filtered_predictions[sample_id] = {
            "boxes": [box for _score, box, _label in detections],
            "labels": [label for _score, _box, label in detections],
            "scores": [score for score, _box, _label in detections],
        }
    by_threshold = []
    sample_errors = {}
    for threshold in IOU_THRESHOLDS:
        class_metrics, errors = _evaluate_at_iou(
            filtered_predictions,
            targets,
            len(class_names),
            threshold,
        )
        by_threshold.append(class_metrics)
        if threshold == 0.5:
            sample_errors = errors
    at_50 = by_threshold[0]
    per_class = [
        {
            "class_index": item["class_index"],
            "class_name": class_names[item["class_index"]],
            "precision": item["precision"],
            "recall": item["recall"],
            "ap50": item["ap"],
            "support": item["support"],
        }
        for item in at_50
    ]
    errors = [
        {"sample_id": sample_id, **counts}
        for sample_id, counts in sorted(sample_errors.items())
        if counts["missed_objects"] or counts["false_positive_objects"]
    ]
    return {
        "map50": sum(item["ap"] for item in at_50) / len(at_50),
        "map50_95": sum(
            item["ap"]
            for threshold_metrics in by_threshold
            for item in threshold_metrics
        )
        / (len(by_threshold) * len(at_50)),
        "precision": sum(item["precision"] for item in at_50) / len(at_50),
        "recall": sum(item["recall"] for item in at_50) / len(at_50),
        "per_class": per_class,
        "errors": errors,
        "evaluation_protocol": {
            "format": "screph.detection-evaluation-protocol.v1",
            "iou_thresholds": list(IOU_THRESHOLDS),
            "prediction_score_floor": PREDICTION_SCORE_FLOOR,
            "max_detections_per_image": MAX_DETECTIONS_PER_IMAGE,
            "ap_interpolation": "coco-101-point",
        },
    }


__all__ = [
    "IOU_THRESHOLDS",
    "MAX_DETECTIONS_PER_IMAGE",
    "PREDICTION_SCORE_FLOOR",
    "evaluate_detection",
]
