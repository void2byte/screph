from __future__ import annotations

from training_execution_fixtures import admit_execution, completion_permit

from pathlib import Path

import pytest

from learning_workspace.training_controller import ImageTrainingController
from project_core import canonical_json_bytes
from training_experiments import (
    TrainingRunEvidence,
    VisionExperimentRequest,
    compare_training_run_evidence,
    publish_vision_experiment,
)
from training_experiments.result_publication import (
    TrainingResultPublicationRequest,
    publish_training_result,
)
from training_experiments.execution import TrainingExecutionEvidence
from training_experiments.metric_refs import (
    metric_name_for_ref,
    metric_ref_for_name,
)
from training_experiments.run_control import WindowsProcessBirth, ProcessIdentity, RunControlStore
from training_experiments.training_output_verification import (
    write_training_output_verification,
)


def _evidence(
    run_id: str,
    *,
    dataset_digest: str = "sha256:" + "1" * 64,
    split_digest: str = "sha256:" + "2" * 64,
    task_ref: str = "classification.single_label.v1",
    class_map: tuple[tuple[str, str], ...] = (
        ("class:cat", "Cat"),
        ("class:dog", "Dog"),
    ),
    accuracy: float = 0.8,
) -> TrainingRunEvidence:
    return TrainingRunEvidence(
        run_id=run_id,
        task_ref=task_ref,
        architecture="mobilenet_v3_small",
        dataset_version_ref="datasets/shared/version.json",
        dataset_version_digest=dataset_digest,
        split_assignment_ref="datasets/shared/split.jsonl",
        split_assignment_digest=split_digest,
        class_map=class_map,
        metric_protocol_ref="metrics:classification-primary",
        metric_protocol_version="1.0.0",
        primary_metric_ref="metric:accuracy",
        primary_metric_direction="maximize",
        metrics=(
            ("metric:accuracy", accuracy),
            ("metric:validation_loss", 0.4),
        ),
        execution=(("executor", "local"), ("world_size", 1)),
    )


def test_run_comparison_ranks_only_exactly_comparable_evidence() -> None:
    comparison = compare_training_run_evidence(
        _evidence("run:" + "1" * 32, accuracy=0.75),
        _evidence("run:" + "2" * 32, accuracy=0.82),
    )

    assert comparison.compatibility == "comparable"
    assert comparison.preferred_run_id == "run:" + "2" * 32
    assert comparison.metrics[0].metric_ref == "metric:accuracy"
    assert comparison.metrics[0].delta == 0.82 - 0.75


def test_run_comparison_does_not_rank_different_dataset_versions() -> None:
    comparison = compare_training_run_evidence(
        _evidence("run:" + "1" * 32),
        _evidence(
            "run:" + "2" * 32,
            dataset_digest="sha256:" + "3" * 64,
            accuracy=0.9,
        ),
    )

    assert comparison.compatibility == "exploratory"
    assert comparison.reason_code == "dataset_version_mismatch"
    assert comparison.preferred_run_id is None
    assert all(row.delta is None for row in comparison.metrics)


def test_run_comparison_rejects_different_class_semantics() -> None:
    comparison = compare_training_run_evidence(
        _evidence("run:" + "1" * 32),
        _evidence(
            "run:" + "2" * 32,
            class_map=(("class:cat", "Cat"), ("class:wolf", "Wolf")),
        ),
    )

    assert comparison.compatibility == "incompatible"
    assert comparison.reason_code == "class_mapping_mismatch"
    assert comparison.metrics == ()


def test_segmentation_worker_metric_names_match_experiment_metric_refs() -> None:
    def evidence(run_id: str, score: float) -> TrainingRunEvidence:
        return TrainingRunEvidence(
            run_id=run_id,
            task_ref="segmentation.instance_masks.v1",
            architecture="maskrcnn_resnet50_fpn",
            dataset_version_ref="datasets/shared/version.json",
            dataset_version_digest="sha256:" + "1" * 64,
            split_assignment_ref="datasets/shared/split.jsonl",
            split_assignment_digest="sha256:" + "2" * 64,
            class_map=(("class:defect", "Defect"),),
            metric_protocol_ref="metrics:instance-segmentation-mask-map",
            metric_protocol_version="1.0.0",
            primary_metric_ref="metric:mask-map50",
            primary_metric_direction="maximize",
            metrics=((metric_ref_for_name("mask_map50"), score),),
            execution=(("executor", "local"), ("world_size", 1)),
        )

    comparison = compare_training_run_evidence(
        evidence("run:" + "1" * 32, 0.61),
        evidence("run:" + "2" * 32, 0.72),
    )

    assert metric_name_for_ref("metric:mask-map50") == "mask_map50"
    assert comparison.compatibility == "comparable"
    assert comparison.primary_metric_ref == "metric:mask-map50"
    assert comparison.preferred_run_id == "run:" + "2" * 32


def _publish_completed_run(
    root: Path,
    *,
    run_token: str,
    dataset_ref: str,
    dataset_digest: str,
    training_view_ref: str,
    training_view_digest: str,
    split_ref: str,
    split_digest: str,
    accuracy: float,
) -> str:
    artifact_root = root / "artifacts"
    run_id = f"run:{run_token}"
    work_dir = root / "run_work" / run_token
    work_dir.mkdir(parents=True)
    base_checkpoint = work_dir / "prepared-base.pt"
    base_checkpoint.write_bytes(b"prepared model state")
    experiment = publish_vision_experiment(
        VisionExperimentRequest(
            task_ref="classification.single_label.v1",
            artifact_root=str(artifact_root),
            run_token=run_token,
            run_id=run_id,
            dataset_version_ref=dataset_ref,
            dataset_version_digest=dataset_digest,
            training_view_ref=training_view_ref,
            training_view_digest=training_view_digest,
            split_ref=split_ref,
            split_digest=split_digest,
            architecture="mobilenet_v3_small",
            pretrained=False,
            base_checkpoint_path=str(base_checkpoint),
            torch_version="2.7.0",
            backend_ref="backend:torchvision",
            backend_version="0.22.0",
            python_version="3.12.10",
            resolved_device="cpu",
            upstream_weights_digest=None,
            upstream_weights_filename=None,
            epochs=2,
            batch_size=4,
            learning_rate=0.001,
            image_size=64,
            seed=42,
            augmentation=False,
        )
    )
    torch = pytest.importorskip("torch")
    state_dict = {"weight": torch.full((2, 2), accuracy)}
    checkpoint_path = work_dir / "best-model.pt"
    torch.save(
        {
            "format": "screph.torchvision-classifier.v1",
            "backend_ref": "backend:torchvision",
            "backend_version": "0.22.0",
            "architecture": "mobilenet_v3_small",
            "class_ids": ["class:cat", "class:dog"],
            "class_names": ["Cat", "Dog"],
            "image_size": 64,
            "experiment_spec_ref": experiment.experiment_ref,
            "experiment_spec_digest": experiment.experiment_digest,
            "state_dict": state_dict,
        },
        checkpoint_path,
    )
    metrics_path = work_dir / "metrics.json"
    metrics_path.write_bytes(
        canonical_json_bytes(
            {
                "task_ref": "classification.single_label.v1",
                "backend_ref": "backend:torchvision",
                "backend_version": "0.22.0",
                "epoch": 2,
                "training_sample_count": 2,
                "validation_sample_count": 2,
                "train_loss": 0.5,
                "validation_loss": 1.0 - accuracy,
                "accuracy": accuracy,
                "macro_f1": accuracy,
                "class_names": ["Cat", "Dog"],
                "errors": [],
            }
        )
    )
    write_training_output_verification(
        torch_module=torch,
        spec={
            "architecture": "mobilenet_v3_small",
            "class_ids": ["class:cat", "class:dog"],
            "class_names": ["Cat", "Dog"],
            "image_size": 64,
            "experiment_spec_ref": experiment.experiment_ref,
            "experiment_spec_digest": experiment.experiment_digest,
        },
        checkpoint_path=checkpoint_path,
        metrics_path=metrics_path,
        task_ref="classification.single_label.v1",
        backend_ref="backend:torchvision",
        backend_version="0.22.0",
        expected_state_dict=state_dict,
        training_sample_count=2,
        validation_sample_count=2,
    )
    published = publish_training_result(
        TrainingResultPublicationRequest(
            artifact_root=str(artifact_root),
            work_dir=str(work_dir),
            run_token=run_token,
            run_id=run_id,
            task_ref="classification.single_label.v1",
            draft_id="dataset:run-comparison",
            draft_revision=1,
            experiment_spec_ref=experiment.experiment_ref,
            experiment_spec_digest=experiment.experiment_digest,
            base_model_ref=experiment.base_model_ref,
            base_model_digest=experiment.base_model_digest,
            architecture="mobilenet_v3_small",
            backend_ref="backend:torchvision",
            pretrained=False,
            epochs=2,
            batch_size=4,
            learning_rate=0.001,
            image_size=64,
            validation_fraction=0.2,
            test_fraction=0.1,
            seed=42,
            augmentation=False,
            requested_device="cpu",
            dataset_version_ref=dataset_ref,
            dataset_version_digest=dataset_digest,
            parent_dataset_version_ref=None,
            dataset_version_diff_ref=None,
            dataset_version_diff_digest=None,
            version_diff_summary=(),
            class_ids=("class:cat", "class:dog"),
            class_names=("Cat", "Dog"),
            execution=TrainingExecutionEvidence(
                executor="local",
                world_size=1,
                batch_size_semantics="per_worker",
                per_worker_batch_size=4,
                effective_global_batch_size=4,
            ),
        )
    )
    attempt_id = f"attempt:{run_token}"
    store = RunControlStore.create(
        work_dir / "control.sqlite3",
        run_id=run_id,
        experiment_id=experiment.experiment_id,
        spec_ref=experiment.experiment_ref,
        spec_digest=experiment.experiment_digest,
        attempt_id=attempt_id,
    )
    lease_nonce = f"lease:{run_token}"
    store.activate_supervisor(
        ProcessIdentity(
            birth=WindowsProcessBirth(pid=4321, process_create_time=1787479200.125),
            launch_nonce=f"launch:{run_token}",
            attempt_id=attempt_id,
        ),
        lease_nonce=lease_nonce,
        owner_id=f"supervisor:{run_token}",
    )
    admit_execution(store, lease_nonce)
    store.mark_training_started(lease_nonce=lease_nonce)
    store.complete(
        completion_permit(store, lease_nonce),
        output_manifest_ref=published.output_manifest_ref,
        output_manifest_digest=published.output_manifest_digest,
    )
    return run_id


def test_training_controller_compares_published_completed_runs(
    tmp_path: Path,
    qtbot,
) -> None:
    from learning_data import ClassificationVersionRequest, freeze_classification_version
    from tests.test_learning_classification_version import _ready_draft
    store, artifacts = _ready_draft(tmp_path, samples_per_class=2)
    request = ClassificationVersionRequest(
        database_path=str(store.database_path), artifact_root=str(artifacts.root_dir),
        dataset_token="comparison", expected_revision=store.revision,
        validation_fraction=0.2, test_fraction=0.1, seed=7,
    )
    store.close()
    dataset = freeze_classification_version(request)
    shared = {
        "dataset_ref": dataset.version_ref,
        "dataset_digest": dataset.version_digest,
        "training_view_ref": dataset.training_view_ref,
        "training_view_digest": dataset.training_view_digest,
        "split_ref": dataset.split_ref,
        "split_digest": dataset.split_digest,
    }
    left_id = _publish_completed_run(
        tmp_path,
        run_token="1" * 32,
        accuracy=0.76,
        **shared,
    )
    right_id = _publish_completed_run(
        tmp_path,
        run_token="2" * 32,
        accuracy=0.84,
        **shared,
    )
    controller = ImageTrainingController(workspace_root=tmp_path)

    comparison = controller.compare_runs(left_id, right_id)

    assert comparison.compatibility == "comparable"
    assert comparison.preferred_run_id == right_id
    assert comparison.metrics[0].metric_ref == "metric:accuracy"
    controller.shutdown()
