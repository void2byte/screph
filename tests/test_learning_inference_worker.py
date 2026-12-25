from __future__ import annotations

from io import BytesIO
import json
from pathlib import Path
from types import SimpleNamespace
import sys

from PySide6.QtGui import QColor, QImage
import pytest

from learning_data import decode_instance_mask_transport
from project_core import ArtifactStore
from training_experiments import ModelPromotionRequest, promote_candidate
from training_experiments.model_checkpoint_contract import CANDIDATE_FORMAT
from training_experiments.training_output_verification import (
    write_training_output_verification,
)
from training_experiments.inference_worker import (
    INFERENCE_RESULT_FORMAT,
    INFERENCE_SPEC_FORMAT,
    InferencePreviewError,
    _await_owner_activation,
    _group_prompt_tensors,
    _read_prompt_segmentation_spec,
    _segmentation_mask_payload,
    run_inference_preview,
)
from training_experiments.prompt_segmentation import (
    MOBILE_SAM_ASSET,
    PROMPT_SEGMENTATION_SPEC_FORMAT,
)

CLASSIFICATION_TASK_REF = "classification.single_label.v1"
DETECTION_TASK_REF = "detection.axis_aligned_boxes.v1"
SEGMENTATION_TASK_REF = "segmentation.instance_masks.v1"


def test_inference_worker_requires_exact_owner_activation(monkeypatch) -> None:
    monkeypatch.setattr(
        sys,
        "stdin",
        SimpleNamespace(buffer=BytesIO(b"owner-token\n")),
    )
    _await_owner_activation("owner-token")

    monkeypatch.setattr(
        sys,
        "stdin",
        SimpleNamespace(buffer=BytesIO(b"wrong-token\n")),
    )
    with pytest.raises(InferencePreviewError, match="exact owner"):
        _await_owner_activation("owner-token")


def test_segmentation_inference_transports_exact_cropped_mask() -> None:
    torch = pytest.importorskip("torch")
    predicted = torch.zeros((1, 7, 9), dtype=torch.float32)
    predicted[0, 2:6, 3:8] = 0.75

    payload = _segmentation_mask_payload(torch, predicted)

    assert payload is not None
    origin_x, origin_y, mask = decode_instance_mask_transport(payload)
    assert (origin_x, origin_y) == (3, 2)
    assert (mask.width, mask.height) == (5, 4)
    assert mask.area == 20


def test_prompt_spec_accepts_grouped_positive_negative_points_and_box(
    tmp_path: Path,
) -> None:
    spec = {
        "format": PROMPT_SEGMENTATION_SPEC_FORMAT,
        "image_path": str(tmp_path / "image.png"),
        "image_content_sha256": "sha256:" + "1" * 64,
        "width": 120,
        "height": 80,
        "model_path": str(tmp_path / MOBILE_SAM_ASSET.filename),
        "model_digest": MOBILE_SAM_ASSET.digest,
        "model_asset_id": MOBILE_SAM_ASSET.asset_id,
        "provider_ref": MOBILE_SAM_ASSET.provider_ref,
        "device": "cpu",
        "points": [[20.0, 30.0, 1], [90.0, 60.0, 0]],
        "box": [10.0, 5.0, 110.0, 75.0],
    }
    path = tmp_path / "prompt-spec.json"
    path.write_text(json.dumps(spec), encoding="utf-8")

    assert _read_prompt_segmentation_spec(path) == spec

    path.write_text(
        json.dumps({**spec, "points": [[20.0, 30.0, True]]}),
        encoding="utf-8",
    )
    with pytest.raises(InferencePreviewError, match="point is invalid"):
        _read_prompt_segmentation_spec(path)


def test_prompt_points_are_one_sam_object_prompt_with_negative_labels() -> None:
    torch = pytest.importorskip("torch")

    points, labels = _group_prompt_tensors(
        torch,
        [[10.0, 20.0], [30.0, 40.0]],
        [1, 0],
        ratio=0.5,
        device=torch.device("cpu"),
    )

    assert tuple(points.shape) == (1, 2, 2)
    assert tuple(labels.shape) == (1, 2)
    assert points.tolist() == [[[5.0, 10.0], [15.0, 20.0]]]
    assert labels.tolist() == [[1, 0]]


def _promoted_initialized_model(
    tmp_path: Path,
    *,
    task_ref: str,
):
    torch = pytest.importorskip("torch")
    pytest.importorskip("torchvision")
    artifacts = ArtifactStore(tmp_path / "artifacts")
    output_dir = tmp_path / "worker-output"
    output_dir.mkdir()
    class_ids = ["class:red", "class:blue"]
    class_names = ["Red", "Blue"]
    image_size = 64

    if task_ref == CLASSIFICATION_TASK_REF:
        from training_experiments.classification_worker import (
            BASE_PREPARATION_SPEC_FORMAT,
            run_base_preparation,
        )

        architecture = "mobilenet_v3_small"
        checkpoint_format = "screph.torchvision-classifier.v1"
        base = run_base_preparation(
            {
                "format": BASE_PREPARATION_SPEC_FORMAT,
                "output_dir": str(output_dir),
                "architecture": architecture,
                "pretrained": False,
                "class_count": len(class_ids),
                "image_size": image_size,
                "seed": 13,
                "requested_device": "cpu",
            }
        )
    elif task_ref == DETECTION_TASK_REF:
        from training_experiments.detection_worker import (
            ARCHITECTURE,
            BASE_PREPARATION_SPEC_FORMAT,
            run_base_preparation,
        )

        architecture = ARCHITECTURE
        checkpoint_format = "screph.torchvision-detector.v1"
        base = run_base_preparation(
            {
                "format": BASE_PREPARATION_SPEC_FORMAT,
                "output_dir": str(output_dir),
                "architecture": architecture,
                "pretrained": False,
                "class_count": len(class_ids),
                "image_size": image_size,
                "seed": 13,
                "requested_device": "cpu",
            }
        )
    elif task_ref == SEGMENTATION_TASK_REF:
        from training_experiments.segmentation_worker import (
            ARCHITECTURE,
            BASE_PREPARATION_SPEC_FORMAT,
            run_base_preparation,
        )

        architecture = ARCHITECTURE
        checkpoint_format = "screph.torchvision-instance-segmenter.v1"
        base = run_base_preparation(
            {
                "format": BASE_PREPARATION_SPEC_FORMAT,
                "output_dir": str(output_dir),
                "architecture": architecture,
                "pretrained": False,
                "class_count": len(class_ids),
                "image_size": image_size,
                "seed": 13,
                "requested_device": "cpu",
            }
        )
    else:
        raise AssertionError(task_ref)

    base_payload = torch.load(
        base["checkpoint_path"],
        map_location="cpu",
        weights_only=True,
    )
    experiment = artifacts.write_json(
        "experiments/test/experiment-spec.json",
        {"format": "test.experiment-spec"},
        producer="test.inference_worker",
    )
    base_model = artifacts.write_file(
        "experiments/test/base-model.pt",
        Path(base["checkpoint_path"]).resolve(strict=True),
        media_type="application/x-pytorch",
        file_ext="pt",
        producer="test.inference_worker",
    )
    dataset = artifacts.write_json(
        "datasets/test/version.json",
        {"format": "test.dataset-version"},
        producer="test.inference_worker",
    )
    task_metrics = {
        CLASSIFICATION_TASK_REF: {
            "accuracy": 0.5,
            "macro_f1": 0.4,
            "validation_loss": 0.6,
        },
        DETECTION_TASK_REF: {
            "map50": 0.5,
            "map50_95": 0.35,
            "precision": 0.6,
            "recall": 0.45,
        },
        SEGMENTATION_TASK_REF: {
            "mask_map50": 0.5,
            "mask_map50_95": 0.35,
            "mask_precision": 0.6,
            "mask_recall": 0.45,
        },
    }[task_ref]
    metrics_payload = {
        "task_ref": task_ref,
        "backend_ref": "backend:torchvision",
        "backend_version": "0.21.0+cpu",
        "epoch": 1,
        "training_sample_count": 2,
        "validation_sample_count": 1,
        "train_loss": 0.5,
        **task_metrics,
        "class_names": class_names,
        "errors": [],
    }
    metrics_path = tmp_path / "metrics.json"
    metrics_path.write_text(
        json.dumps(metrics_payload, sort_keys=True, separators=(",", ":")),
        encoding="utf-8",
    )
    checkpoint_payload = {
        "format": checkpoint_format,
        "backend_ref": "backend:torchvision",
        "backend_version": "0.21.0+cpu",
        "architecture": architecture,
        "class_ids": class_ids,
        "class_names": class_names,
        "image_size": image_size,
        "experiment_spec_ref": experiment.artifact_ref,
        "experiment_spec_digest": experiment.content_sha256,
        "base_model_ref": base_model.artifact_ref,
        "base_model_digest": base_model.content_sha256,
        "selected_epoch": 0,
        "state_dict": base_payload["state_dict"],
    }
    if task_ref == CLASSIFICATION_TASK_REF:
        checkpoint_payload["selection_metric"] = "accuracy"
        checkpoint_payload["normalization"] = {
            "mean": [0.485, 0.456, 0.406],
            "std": [0.229, 0.224, 0.225],
        }
    elif task_ref == DETECTION_TASK_REF:
        checkpoint_payload["selection_metric"] = "map50"
    else:
        checkpoint_payload["selection_metric"] = "mask_map50"
    checkpoint_path = tmp_path / "best-model.pt"
    torch.save(checkpoint_payload, checkpoint_path)
    receipt_path = write_training_output_verification(
        torch_module=torch,
        spec={
            "architecture": architecture,
            "class_ids": class_ids,
            "class_names": class_names,
            "image_size": image_size,
            "experiment_spec_ref": experiment.artifact_ref,
            "experiment_spec_digest": experiment.content_sha256,
        },
        checkpoint_path=checkpoint_path,
        metrics_path=metrics_path,
        task_ref=task_ref,
        backend_ref="backend:torchvision",
        backend_version="0.21.0+cpu",
        expected_state_dict=base_payload["state_dict"],
        training_sample_count=2,
        validation_sample_count=1,
    )
    checkpoint = artifacts.write_file(
        "experiments/test/best-model.pt",
        checkpoint_path.resolve(strict=True),
        media_type="application/x-pytorch",
        file_ext="pt",
        producer="test.inference_worker",
    )
    metrics = artifacts.write_file(
        "experiments/test/metrics.json",
        metrics_path,
        file_ext="json",
        producer="test.inference_worker",
    )
    candidate = artifacts.write_json(
        "experiments/test/candidate-model.json",
        {
            "format": CANDIDATE_FORMAT,
            "run_id": "run:inference-test",
            "task_ref": task_ref,
            "architecture": architecture,
            "backend_ref": "backend:torchvision",
            "backend_version": "0.21.0+cpu",
            "pretrained": False,
            "experiment_spec_ref": experiment.artifact_ref,
            "experiment_spec_digest": experiment.content_sha256,
            "base_model_ref": base_model.artifact_ref,
            "base_model_digest": base_model.content_sha256,
            "dataset_version_ref": dataset.artifact_ref,
            "dataset_version_digest": dataset.content_sha256,
            "checkpoint_ref": checkpoint.artifact_ref,
            "checkpoint_digest": checkpoint.content_sha256,
            "metrics_ref": metrics.artifact_ref,
            "metrics_digest": metrics.content_sha256,
            "output_verification": json.loads(
                receipt_path.read_text(encoding="utf-8")
            ),
            "execution": {
                "executor": "local",
                "world_size": 1,
                "batch_size_semantics": "per_worker",
                "per_worker_batch_size": 1,
                "effective_global_batch_size": 1,
            },
            "recipe": {"image_size": image_size},
            "class_ids": class_ids,
            "class_names": class_names,
            "created_at": "2026-08-24T00:00:00Z",
        },
        producer="test.inference_worker",
    )
    promoted = promote_candidate(
        ModelPromotionRequest(
            artifact_root=str(artifacts.root_dir),
            candidate_manifest_ref=candidate.artifact_ref,
            candidate_manifest_digest=candidate.content_sha256,
            name="Initialized preview model",
            model_description="Classifies the small images used by preview tests.",
            intended_use="Exercise the local preview contract in tests.",
            confidence_threshold=0.5,
            note="Random initialized weights; no quality claim.",
        )
    )
    image_path = tmp_path / "preview.png"
    image = QImage(48, 40, QImage.Format.Format_RGB32)
    image.fill(QColor("#c2410c"))
    assert image.save(str(image_path), "PNG")
    return artifacts, promoted, image_path


@pytest.mark.parametrize(
    "task_ref",
    (CLASSIFICATION_TASK_REF, DETECTION_TASK_REF, SEGMENTATION_TASK_REF),
)
def test_inference_preview_loads_only_promoted_torchvision_models(
    tmp_path: Path,
    task_ref: str,
) -> None:
    artifacts, promoted, image_path = _promoted_initialized_model(
        tmp_path,
        task_ref=task_ref,
    )
    spec = {
        "format": INFERENCE_SPEC_FORMAT,
        "artifact_root": str(artifacts.root_dir),
        "model_manifest_ref": promoted.manifest_ref,
        "model_manifest_digest": promoted.manifest_digest,
        "image_paths": [str(image_path.resolve(strict=True))],
        "device": "cpu",
    }

    result = run_inference_preview(spec)

    assert result["format"] == INFERENCE_RESULT_FORMAT
    assert result["purpose"] == "interactive_preview_not_evaluation"
    assert result["task_ref"] == task_ref
    assert result["device"] == "cpu"
    assert len(result["results"]) == 1
    image_result = result["results"][0]
    assert image_result["image_path"] == str(image_path.resolve(strict=True))
    assert image_result["width"] == 48
    assert image_result["height"] == 40
    assert image_result["latency_ms"] >= 0.0
    if task_ref == CLASSIFICATION_TASK_REF:
        assert 1 <= len(image_result["predictions"]) <= 3
    else:
        assert isinstance(image_result["predictions"], list)
        if task_ref == SEGMENTATION_TASK_REF:
            assert all("mask" in item for item in image_result["predictions"])

    with pytest.raises(InferencePreviewError, match="digest changed"):
        run_inference_preview(
            {
                **spec,
                "model_manifest_digest": "sha256:" + "0" * 64,
            }
        )
