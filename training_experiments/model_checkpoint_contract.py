"""Strict current identities for Screph image-training checkpoints."""

from __future__ import annotations

from training_experiments.model_catalog import (
    TORCHVISION_BACKEND_REF,
    ULTRALYTICS_BACKEND_REF,
)

CLASSIFICATION_TASK_REF = "classification.single_label.v1"
DETECTION_TASK_REF = "detection.axis_aligned_boxes.v1"
SEGMENTATION_TASK_REF = "segmentation.instance_masks.v1"

CLASSIFICATION_CHECKPOINT_FORMAT = "screph.torchvision-classifier.v1"
DETECTION_CHECKPOINT_FORMAT = "screph.torchvision-detector.v1"
SEGMENTATION_CHECKPOINT_FORMAT = "screph.torchvision-instance-segmenter.v1"
ULTRALYTICS_DETECTION_CHECKPOINT_FORMAT = "screph.ultralytics-detector.v1"
ULTRALYTICS_SEGMENTATION_CHECKPOINT_FORMAT = "screph.ultralytics-segmenter.v1"

CANDIDATE_FORMAT = "screph.image-model-candidate.v4"

_CHECKPOINT_FORMATS = {
    (CLASSIFICATION_TASK_REF, TORCHVISION_BACKEND_REF): (
        CLASSIFICATION_CHECKPOINT_FORMAT
    ),
    (DETECTION_TASK_REF, TORCHVISION_BACKEND_REF): DETECTION_CHECKPOINT_FORMAT,
    (DETECTION_TASK_REF, ULTRALYTICS_BACKEND_REF): (
        ULTRALYTICS_DETECTION_CHECKPOINT_FORMAT
    ),
    (SEGMENTATION_TASK_REF, TORCHVISION_BACKEND_REF): (
        SEGMENTATION_CHECKPOINT_FORMAT
    ),
    (SEGMENTATION_TASK_REF, ULTRALYTICS_BACKEND_REF): (
        ULTRALYTICS_SEGMENTATION_CHECKPOINT_FORMAT
    ),
}


def checkpoint_format_for(task_ref: str, backend_ref: str) -> str:
    try:
        return _CHECKPOINT_FORMATS[(task_ref, backend_ref)]
    except KeyError as error:
        raise ValueError(
            f"Unsupported training checkpoint identity: {task_ref} / {backend_ref}"
        ) from error


__all__ = [
    "CANDIDATE_FORMAT",
    "CLASSIFICATION_CHECKPOINT_FORMAT",
    "CLASSIFICATION_TASK_REF",
    "DETECTION_CHECKPOINT_FORMAT",
    "DETECTION_TASK_REF",
    "SEGMENTATION_CHECKPOINT_FORMAT",
    "SEGMENTATION_TASK_REF",
    "ULTRALYTICS_DETECTION_CHECKPOINT_FORMAT",
    "ULTRALYTICS_SEGMENTATION_CHECKPOINT_FORMAT",
    "checkpoint_format_for",
]
