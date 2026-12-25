from __future__ import annotations

import pytest

from training_experiments.autotuning import (
    DRAFT_DATASET_CONTEXT,
    TrainingDatasetIdentity,
    TrainingDatasetProfile,
    TrainingDatasetProfileError,
    build_training_dataset_profile,
)
from training_experiments.model_catalog import (
    CLASSIFICATION_TASK_REF,
    DETECTION_TASK_REF,
    INSTANCE_SEGMENTATION_TASK_REF,
)


def _identity() -> TrainingDatasetIdentity:
    return TrainingDatasetIdentity(
        context_kind=DRAFT_DATASET_CONTEXT,
        dataset_id="dataset:profile-test",
        draft_revision=7,
    )


def test_classification_profile_is_canonical_and_round_trips_exactly() -> None:
    rows = (
        {
            "sample_id": "sample-1",
            "group_id": "group-1",
            "split": "train",
            "width": 320,
            "height": 200,
            "class_id": "class-a",
        },
        {
            "sample_id": "sample-2",
            "group_id": "group-2",
            "split": "train",
            "width": 200,
            "height": 200,
            "class_id": "class-b",
        },
        {
            "sample_id": "sample-3",
            "group_id": "group-3",
            "split": "validation",
            "width": 640,
            "height": 320,
            "class_id": "class-a",
        },
    )

    profile = build_training_dataset_profile(
        task_ref=CLASSIFICATION_TASK_REF,
        identity=_identity(),
        class_ids=("class-a", "class-b"),
        rows=rows,
    )

    assert profile.train_sample_count == 2
    assert profile.validation_sample_count == 1
    assert profile.object_count == 0
    assert profile.instance_count == 0
    assert profile.image_width_px.minimum == 200.0
    assert profile.image_width_px.maximum == 640.0
    assert profile.to_document()["test_access"] == "denied"
    restored = TrainingDatasetProfile.from_document(profile.to_document())
    assert restored == profile
    assert restored.canonical_bytes == profile.canonical_bytes
    assert restored.canonical_digest == profile.canonical_digest


def test_detection_and_segmentation_extract_task_specific_evidence() -> None:
    detection = build_training_dataset_profile(
        task_ref=DETECTION_TASK_REF,
        identity=_identity(),
        class_ids=("target",),
        rows=(
            {
                "sample_id": "detect-train",
                "group_id": "detect-group-train",
                "split": "train",
                "width": 100,
                "height": 100,
                "objects": (
                    {
                        "class_id": "target",
                        "bbox": {"x": 10, "y": 20, "w": 10, "h": 20},
                    },
                ),
            },
            {
                "sample_id": "detect-validation",
                "group_id": "detect-group-validation",
                "split": "validation",
                "width": 100,
                "height": 100,
                "objects": (),
            },
        ),
    )
    assert detection.object_count == 1
    assert detection.empty_sample_count == 1
    assert detection.bbox_area_ratio is not None
    assert detection.bbox_area_ratio.median == 0.02
    assert detection.mask_area_ratio is None

    segmentation = build_training_dataset_profile(
        task_ref=INSTANCE_SEGMENTATION_TASK_REF,
        identity=_identity(),
        class_ids=("part",),
        rows=(
            {
                "sample_id": "segment-train",
                "group_id": "segment-group-train",
                "split": "train",
                "width": 100,
                "height": 100,
                "instances": (
                    {
                        "class_id": "part",
                        "area": 125,
                        "bbox": {"x": 2, "y": 3, "w": 10, "h": 20},
                        "approximation_flags": ("polygon_rasterized",),
                    },
                ),
            },
            {
                "sample_id": "segment-validation",
                "group_id": "segment-group-validation",
                "split": "validation",
                "width": 100,
                "height": 100,
                "instances": (),
            },
        ),
    )
    assert segmentation.instance_count == 1
    assert segmentation.object_count == 0
    assert segmentation.mask_area_ratio is not None
    assert segmentation.mask_area_ratio.median == 0.0125
    assert segmentation.approximation_flags == ("polygon_rasterized",)
    assert "dataset_profile.approximate_mask_evidence" in segmentation.warnings


def test_profile_rejects_locked_test_and_artifact_fields_fail_closed() -> None:
    test_row = {
        "sample_id": "locked-test-sample",
        "group_id": "locked-test-group",
        "split": "test",
        "width": 224,
        "height": 224,
        "class_id": "class-a",
    }
    with pytest.raises(TrainingDatasetProfileError, match="Locked-test rows"):
        build_training_dataset_profile(
            task_ref=CLASSIFICATION_TASK_REF,
            identity=_identity(),
            class_ids=("class-a",),
            rows=(test_row,),
        )

    row_with_path = dict(test_row, split="train", artifact_path="C:/raw/image.png")
    with pytest.raises(TrainingDatasetProfileError, match="fields differ"):
        build_training_dataset_profile(
            task_ref=CLASSIFICATION_TASK_REF,
            identity=_identity(),
            class_ids=("class-a",),
            rows=(row_with_path,),
        )


def test_profile_rejects_a_group_shared_by_train_and_validation() -> None:
    rows = (
        {
            "sample_id": "sample-train",
            "group_id": "shared-group",
            "split": "train",
            "width": 224,
            "height": 224,
            "class_id": "class-a",
        },
        {
            "sample_id": "sample-validation",
            "group_id": "shared-group",
            "split": "validation",
            "width": 224,
            "height": 224,
            "class_id": "class-a",
        },
    )
    with pytest.raises(TrainingDatasetProfileError, match="multiple roles"):
        build_training_dataset_profile(
            task_ref=CLASSIFICATION_TASK_REF,
            identity=_identity(),
            class_ids=("class-a",),
            rows=rows,
        )
