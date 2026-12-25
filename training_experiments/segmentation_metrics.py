"""Pure mask-IoU metric protocol for instance segmentation."""

from __future__ import annotations


MASK_IOU_THRESHOLDS = tuple(round(0.5 + index * 0.05, 2) for index in range(10))
PREDICTION_SCORE_FLOOR = 0.05
MAX_INSTANCES_PER_IMAGE = 100


def _mask_iou(left: bytes, right: bytes) -> float:
    if type(left) is not bytes or type(right) is not bytes or len(left) != len(right):
        raise ValueError("mask payloads must be equal-length bytes")
    intersection = sum(
        (left_value & right_value).bit_count()
        for left_value, right_value in zip(left, right)
    )
    union = sum(
        (left_value | right_value).bit_count()
        for left_value, right_value in zip(left, right)
    )
    return 0.0 if union == 0 else intersection / union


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
        sample_id: {"missed_instances": 0, "false_positive_instances": 0}
        for sample_id in targets
    }
    for class_index in range(class_count):
        label = class_index + 1
        truth_by_sample = {
            sample_id: [
                mask
                for mask, truth_label in zip(target["masks"], target["labels"])
                if truth_label == label
            ]
            for sample_id, target in targets.items()
        }
        total_truth = sum(len(items) for items in truth_by_sample.values())
        candidates = sorted(
            (
                (score, sample_id, mask)
                for sample_id, prediction in predictions.items()
                for mask, predicted_label, score in zip(
                    prediction["masks"],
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
        for _score, sample_id, predicted_mask in candidates:
            truths = truth_by_sample[sample_id]
            best_index = -1
            best_iou = -1.0
            for index, truth_mask in enumerate(truths):
                if index in matched[sample_id]:
                    continue
                iou = _mask_iou(predicted_mask, truth_mask)
                if iou > best_iou:
                    best_iou = iou
                    best_index = index
            hit = best_index >= 0 and best_iou >= threshold
            true_positive.append(1 if hit else 0)
            false_positive.append(0 if hit else 1)
            if hit:
                matched[sample_id].add(best_index)
            elif threshold == 0.5:
                sample_errors[sample_id]["false_positive_instances"] += 1
        if threshold == 0.5:
            for sample_id, truths in truth_by_sample.items():
                sample_errors[sample_id]["missed_instances"] += len(truths) - len(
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


def evaluate_instance_segmentation(predictions, targets, class_names):
    filtered_predictions = {}
    for sample_id, prediction in predictions.items():
        instances = sorted(
            (
                (float(score), mask, int(label))
                for mask, label, score in zip(
                    prediction["masks"],
                    prediction["labels"],
                    prediction["scores"],
                )
                if float(score) >= PREDICTION_SCORE_FLOOR
            ),
            key=lambda item: -item[0],
        )[:MAX_INSTANCES_PER_IMAGE]
        filtered_predictions[sample_id] = {
            "masks": [mask for _score, mask, _label in instances],
            "labels": [label for _score, _mask, label in instances],
            "scores": [score for score, _mask, _label in instances],
        }
    by_threshold = []
    sample_errors = {}
    for threshold in MASK_IOU_THRESHOLDS:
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
        if counts["missed_instances"] or counts["false_positive_instances"]
    ]
    return {
        "mask_map50": sum(item["ap"] for item in at_50) / len(at_50),
        "mask_map50_95": sum(
            item["ap"]
            for threshold_metrics in by_threshold
            for item in threshold_metrics
        )
        / (len(by_threshold) * len(at_50)),
        "mask_precision": sum(item["precision"] for item in at_50) / len(at_50),
        "mask_recall": sum(item["recall"] for item in at_50) / len(at_50),
        "per_class": per_class,
        "errors": errors,
        "evaluation_protocol": {
            "format": "screph.instance-segmentation-evaluation-protocol.v1",
            "iou_kind": "binary_mask",
            "iou_thresholds": list(MASK_IOU_THRESHOLDS),
            "prediction_mask_threshold": 0.5,
            "prediction_score_floor": PREDICTION_SCORE_FLOOR,
            "max_instances_per_image": MAX_INSTANCES_PER_IMAGE,
            "ap_interpolation": "coco-101-point",
        },
    }


__all__ = [
    "MASK_IOU_THRESHOLDS",
    "MAX_INSTANCES_PER_IMAGE",
    "PREDICTION_SCORE_FLOOR",
    "evaluate_instance_segmentation",
]
