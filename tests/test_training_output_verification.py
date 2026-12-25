from __future__ import annotations

import json
from pathlib import Path

import pytest

from project_core import ArtifactStore
from training_experiments.model_checkpoint_contract import CANDIDATE_FORMAT
from training_experiments.training_output_verification import (
    TrainingOutputVerificationError,
    load_training_output_verification,
    require_candidate_output_verification,
    write_training_output_verification,
)


def _spec() -> dict[str, object]:
    return {
        "architecture": "mobilenet_v3_small",
        "class_ids": ["class:cat", "class:dog"],
        "class_names": ["Cat", "Dog"],
        "image_size": 64,
        "experiment_spec_ref": "experiments/runs/test/experiment-spec.json",
        "experiment_spec_digest": "sha256:" + "1" * 64,
    }


def _metrics() -> dict[str, object]:
    return {
        "task_ref": "classification.single_label.v1",
        "backend_ref": "backend:torchvision",
        "backend_version": "0.21.0+cpu",
        "epoch": 1,
        "training_sample_count": 5,
        "validation_sample_count": 2,
        "train_loss": 0.5,
        "validation_loss": 0.6,
        "accuracy": 0.5,
        "macro_f1": 0.4,
        "class_names": ["Cat", "Dog"],
        "errors": [],
    }


def _write_metrics(path: Path) -> None:
    path.write_text(
        json.dumps(_metrics(), sort_keys=True, separators=(",", ":")),
        encoding="utf-8",
    )


def test_output_verification_rejects_unreadable_checkpoint(tmp_path: Path) -> None:
    torch = pytest.importorskip("torch")
    checkpoint_path = tmp_path / "best-model.pt"
    checkpoint_path.write_bytes(b"not a torch checkpoint")
    metrics_path = tmp_path / "metrics.json"
    _write_metrics(metrics_path)

    with pytest.raises(
        TrainingOutputVerificationError,
        match="cannot be reloaded safely",
    ):
        write_training_output_verification(
            torch_module=torch,
            spec=_spec(),
            checkpoint_path=checkpoint_path,
            metrics_path=metrics_path,
            task_ref="classification.single_label.v1",
            backend_ref="backend:torchvision",
            backend_version="0.21.0+cpu",
            expected_state_dict={"weight": torch.ones(2, 2)},
            training_sample_count=5,
            validation_sample_count=2,
        )


def test_output_verification_reports_missing_receipt_as_integrity_error(
    tmp_path: Path,
) -> None:
    (tmp_path / "best-model.pt").write_bytes(b"checkpoint")
    _write_metrics(tmp_path / "metrics.json")

    with pytest.raises(
        TrainingOutputVerificationError,
        match="receipt is unreadable",
    ):
        load_training_output_verification(
            work_dir=tmp_path,
            task_ref="classification.single_label.v1",
            backend_ref="backend:torchvision",
            backend_version="0.21.0+cpu",
            architecture="mobilenet_v3_small",
            class_ids=("class:cat", "class:dog"),
            class_names=("Cat", "Dog"),
            image_size=64,
            experiment_spec_ref="experiments/runs/test/experiment-spec.json",
            experiment_spec_digest="sha256:" + "1" * 64,
            training_sample_count=5,
            validation_sample_count=2,
        )


@pytest.mark.parametrize(
    "invalid_output, message",
    [
        ("noncanonical_metrics", "metrics are unreadable"),
        ("nan_weights", "non-finite values"),
        ("accuracy_above_one", "cannot exceed 1"),
        ("fractional_sample_count", "positive integer"),
    ],
)
def test_output_verification_rejects_invalid_saved_outputs(
    tmp_path: Path, invalid_output: str, message: str
) -> None:
    torch = pytest.importorskip("torch")
    spec = _spec()
    state_dict = {"weight": torch.ones(2, 2)}
    if invalid_output == "nan_weights":
        state_dict["weight"][0, 0] = float("nan")
    checkpoint_path = tmp_path / "best-model.pt"
    torch.save(
        {
            "format": "screph.torchvision-classifier.v1",
            "backend_ref": "backend:torchvision",
            "backend_version": "0.21.0+cpu",
            "architecture": spec["architecture"],
            "class_ids": spec["class_ids"],
            "class_names": spec["class_names"],
            "image_size": spec["image_size"],
            "experiment_spec_ref": spec["experiment_spec_ref"],
            "experiment_spec_digest": spec["experiment_spec_digest"],
            "state_dict": state_dict,
        },
        checkpoint_path,
    )
    metrics_path = tmp_path / "metrics.json"
    metrics = _metrics()
    if invalid_output == "accuracy_above_one":
        metrics["accuracy"] = 1.5
    elif invalid_output == "fractional_sample_count":
        metrics["training_sample_count"] = 5.0
    metrics_path.write_text(
        json.dumps(metrics, indent=2)
        if invalid_output == "noncanonical_metrics"
        else json.dumps(metrics, sort_keys=True, separators=(",", ":")),
        encoding="utf-8",
    )

    with pytest.raises(TrainingOutputVerificationError, match=message):
        write_training_output_verification(
            torch_module=torch,
            spec=spec,
            checkpoint_path=checkpoint_path,
            metrics_path=metrics_path,
            task_ref="classification.single_label.v1",
            backend_ref="backend:torchvision",
            backend_version="0.21.0+cpu",
            expected_state_dict=state_dict,
            training_sample_count=5,
            validation_sample_count=2,
        )


def test_candidate_verification_is_bound_to_exact_output_identity(
    tmp_path: Path,
) -> None:
    torch = pytest.importorskip("torch")
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    spec = _spec()
    state_dict = {"weight": torch.ones(2, 2)}
    checkpoint_path = work_dir / "best-model.pt"
    torch.save(
        {
            "format": "screph.torchvision-classifier.v1",
            "backend_ref": "backend:torchvision",
            "backend_version": "0.21.0+cpu",
            "architecture": spec["architecture"],
            "class_ids": spec["class_ids"],
            "class_names": spec["class_names"],
            "image_size": spec["image_size"],
            "experiment_spec_ref": spec["experiment_spec_ref"],
            "experiment_spec_digest": spec["experiment_spec_digest"],
            "state_dict": state_dict,
        },
        checkpoint_path,
    )
    metrics_path = work_dir / "metrics.json"
    _write_metrics(metrics_path)
    receipt_path = write_training_output_verification(
        torch_module=torch,
        spec=spec,
        checkpoint_path=checkpoint_path,
        metrics_path=metrics_path,
        task_ref="classification.single_label.v1",
        backend_ref="backend:torchvision",
        backend_version="0.21.0+cpu",
        expected_state_dict=state_dict,
        training_sample_count=5,
        validation_sample_count=2,
    )
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))

    artifacts = ArtifactStore(tmp_path / "artifacts")
    checkpoint = artifacts.write_file(
        "experiments/runs/test/best-model.pt",
        checkpoint_path,
        file_ext="pt",
        producer="test.output_verification",
    )
    metrics = artifacts.write_file(
        "experiments/runs/test/metrics.json",
        metrics_path,
        file_ext="json",
        producer="test.output_verification",
    )
    candidate = {
        "format": CANDIDATE_FORMAT,
        "task_ref": "classification.single_label.v1",
        "backend_ref": "backend:torchvision",
        "backend_version": "0.21.0+cpu",
        "architecture": "mobilenet_v3_small",
        "class_ids": ["class:cat", "class:dog"],
        "class_names": ["Cat", "Dog"],
        "recipe": {"image_size": 64},
        "experiment_spec_ref": spec["experiment_spec_ref"],
        "experiment_spec_digest": spec["experiment_spec_digest"],
        "checkpoint_ref": checkpoint.artifact_ref,
        "checkpoint_digest": checkpoint.content_sha256,
        "metrics_ref": metrics.artifact_ref,
        "metrics_digest": metrics.content_sha256,
        "output_verification": receipt,
    }
    assert require_candidate_output_verification(artifacts, candidate) == receipt

    mismatched = {**candidate, "task_ref": "detection.axis_aligned_boxes.v1"}
    with pytest.raises(TrainingOutputVerificationError, match="mismatched task_ref"):
        require_candidate_output_verification(artifacts, mismatched)
