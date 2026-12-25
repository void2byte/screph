from __future__ import annotations

from pathlib import Path

import pytest

from training_experiments.model_catalog import (
    ACCURACY_GROUP,
    BALANCED_GROUP,
    CLASSIFICATION_TASK_REF,
    COMPACT_GROUP,
    DETECTION_TASK_REF,
    INSTANCE_SEGMENTATION_TASK_REF,
    REALTIME_GROUP,
    TRAINING_MODEL_DEFINITIONS,
    TRAINING_MODEL_GROUPS,
    ULTRALYTICS_BACKEND_REF,
    TrainingModelDefinition,
    TrainingModelQualification,
    recommended_model_for_task,
    supported_model_architectures,
    training_backend_definition,
    training_model_definition,
    validate_training_model_image_size,
)
from training_experiments.training_model_assets import (
    TRAINING_MODEL_ASSETS,
    ULTRALYTICS_WEIGHT_ASSETS,
)


def test_model_catalog_groups_every_qualified_architecture_by_specialization() -> None:
    assert tuple(group.group_id for group in TRAINING_MODEL_GROUPS) == (
        COMPACT_GROUP,
        BALANCED_GROUP,
        ACCURACY_GROUP,
        REALTIME_GROUP,
    )
    assert {model.group_id for model in TRAINING_MODEL_DEFINITIONS} == {
        COMPACT_GROUP,
        BALANCED_GROUP,
        ACCURACY_GROUP,
        REALTIME_GROUP,
    }
    assert all(model.summary for model in TRAINING_MODEL_DEFINITIONS)
    assert all(model.best_for for model in TRAINING_MODEL_DEFINITIONS)
    assert all(model.limitation for model in TRAINING_MODEL_DEFINITIONS)
    assert all(model.reference_metric for model in TRAINING_MODEL_DEFINITIONS)
    assert all(
        model.qualification is TrainingModelQualification.SOURCE_VERIFIED
        and model.qualification_evidence_ref
        for model in TRAINING_MODEL_DEFINITIONS
    )
    assert {
        model.qualification_evidence_ref
        for model in TRAINING_MODEL_DEFINITIONS
        if model.backend_ref == "backend:torchvision"
    } == {"tests/test_training_model_factories.py"}
    assert {
        model.qualification_evidence_ref
        for model in TRAINING_MODEL_DEFINITIONS
        if model.backend_ref == "backend:ultralytics"
    } == {"tests/test_training_models_managed_runtime.py"}
    assert all(
        Path(model.qualification_evidence_ref).is_file()
        for model in TRAINING_MODEL_DEFINITIONS
    )
    assert {
        model.task_ref for model in TRAINING_MODEL_DEFINITIONS if model.extended
    } == {
        CLASSIFICATION_TASK_REF,
        DETECTION_TASK_REF,
        INSTANCE_SEGMENTATION_TASK_REF,
    }


def test_new_catalog_record_is_preview_until_qualification_is_explicit() -> None:
    preview = TrainingModelDefinition(
        "preview_architecture",
        CLASSIFICATION_TASK_REF,
        COMPACT_GROUP,
        "Preview architecture",
        "test",
        "Preview summary",
        "Preview use",
        "Preview limitation",
        "No product metric",
        qualification_evidence_ref="tests/evidence/preview-review.md",
    )

    assert preview.qualification is TrainingModelQualification.PREVIEW

    with pytest.raises(ValueError, match="qualification_evidence_ref"):
        TrainingModelDefinition(
            "unreviewed_architecture",
            CLASSIFICATION_TASK_REF,
            COMPACT_GROUP,
            "Unreviewed architecture",
            "test",
            "Unreviewed summary",
            "Unreviewed use",
            "Unreviewed limitation",
            "No product metric",
        )


def test_catalog_weights_and_worker_architectures_are_the_same_closed_set() -> None:
    catalog_keys = {
        (model.task_ref, model.architecture) for model in TRAINING_MODEL_DEFINITIONS
    }
    weight_keys = {
        (asset.task_ref, asset.architecture) for asset in TRAINING_MODEL_ASSETS
    }

    assert catalog_keys == weight_keys
    assert supported_model_architectures(CLASSIFICATION_TASK_REF) == (
        "mobilenet_v3_small",
        "efficientnet_b0",
        "convnext_tiny",
        "efficientnet_v2_s",
        "resnet50",
        "resnet18",
        "swin_v2_t",
    )
    assert supported_model_architectures(DETECTION_TASK_REF) == (
        "fasterrcnn_mobilenet_v3_large_320_fpn",
        "fasterrcnn_resnet50_fpn_v2",
        "ssdlite320_mobilenet_v3_large",
        "retinanet_resnet50_fpn_v2",
        "fcos_resnet50_fpn",
        "yolo11n",
        "yolo11s",
        "yolo11m",
        "rtdetr-l",
    )
    assert supported_model_architectures(INSTANCE_SEGMENTATION_TASK_REF) == (
        "maskrcnn_resnet50_fpn",
        "maskrcnn_resnet50_fpn_v2",
        "yolo11n-seg",
        "yolo11s-seg",
    )


def test_catalog_has_one_recommended_model_per_task_and_rejects_unknown_models() -> (
    None
):
    assert recommended_model_for_task(CLASSIFICATION_TASK_REF).architecture == (
        "mobilenet_v3_small"
    )
    assert recommended_model_for_task(DETECTION_TASK_REF).architecture == (
        "fasterrcnn_mobilenet_v3_large_320_fpn"
    )
    assert (
        recommended_model_for_task(INSTANCE_SEGMENTATION_TASK_REF).architecture
        == "maskrcnn_resnet50_fpn"
    )

    with pytest.raises(ValueError, match="Unsupported training model"):
        training_model_definition(CLASSIFICATION_TASK_REF, "unknown_checkpoint")


def test_ultralytics_catalog_uses_exact_verified_assets_and_backend_identity() -> None:
    assert tuple(asset.architecture for asset in ULTRALYTICS_WEIGHT_ASSETS) == (
        "yolo11n",
        "yolo11s",
        "yolo11m",
        "rtdetr-l",
        "yolo11n-seg",
        "yolo11s-seg",
    )
    assert all(
        asset.backend_ref == "backend:ultralytics"
        for asset in ULTRALYTICS_WEIGHT_ASSETS
    )
    assert all(
        len(asset.sha256) == 64 and asset.size_bytes > 0
        for asset in ULTRALYTICS_WEIGHT_ASSETS
    )
    assert training_model_definition(DETECTION_TASK_REF, "yolo11n").requires_pretrained


def test_ultralytics_catalog_selects_public_agpl_license_without_enterprise_gate() -> (
    None
):
    backend = training_backend_definition(ULTRALYTICS_BACKEND_REF)

    assert backend.architecture_license == "AGPL-3.0-only"
    assert backend.backend_license == "AGPL-3.0-only"
    assert "v8.3.181/LICENSE" in backend.backend_license_url
    assert "Enterprise" not in backend.trained_output_terms
    assert backend.trained_output_terms.startswith("AGPL-3.0-only")


def test_model_specific_image_size_limits_are_closed_catalog_data() -> None:
    assert (
        validate_training_model_image_size(
            DETECTION_TASK_REF,
            "ssdlite320_mobilenet_v3_large",
            320,
        )
        == 320
    )
    with pytest.raises(ValueError, match="requires image_size=320"):
        validate_training_model_image_size(
            DETECTION_TASK_REF,
            "ssdlite320_mobilenet_v3_large",
            256,
        )

    assert (
        validate_training_model_image_size(
            DETECTION_TASK_REF,
            "rtdetr-l",
            128,
        )
        == 128
    )
    with pytest.raises(ValueError, match="requires image_size >= 128"):
        validate_training_model_image_size(
            DETECTION_TASK_REF,
            "rtdetr-l",
            64,
        )
