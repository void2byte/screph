from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QColor, QImage
import pytest

from learning_data import (
    ClassificationDraftStore,
    ClassificationVersionRequest,
    MediaSourceKind,
    ImageClassDefinition,
    ImageSampleImport,
    freeze_classification_version,
)
from project_core import ArtifactStore
from training_experiments import (
    FinalEvaluationRequest,
    VisionExperimentRequest,
    prepare_final_evaluation,
    publish_vision_experiment,
    publish_final_evaluation_result,
)
from training_experiments.classification_worker import (
    BASE_PREPARATION_SPEC_FORMAT,
    PREPROCESSING_PREVIEW_SPEC_FORMAT,
    WORKER_SPEC_FORMAT,
    run_base_preparation,
    run_preprocessing_preview,
    run_training,
)
from training_experiments.resume_checkpoint import (
    load_resume_checkpoint_metadata,
)
from training_experiments.final_evaluation_worker import (
    FINAL_EVALUATION_WORKER_SPEC_FORMAT,
    run_final_evaluation,
)
from training_experiments.result_publication import (
    TrainingResultPublicationRequest,
    publish_training_result,
)
from training_experiments.execution import TrainingExecutionEvidence
from training_experiments.ray_classification_qualification import (
    FrozenEvaluationSpec,
    evaluate_frozen_candidate_locally,
)
from training_experiments.vision_preprocessing import (
    PREPROCESSING_PREVIEW_RESULT_FORMAT,
)


def test_torchvision_worker_trains_and_exports_a_real_checkpoint(
    tmp_path: Path,
) -> None:
    pytest.importorskip("torch")
    pytest.importorskip("torchvision")
    artifact_root = tmp_path / "artifacts"
    artifact_root.mkdir()
    artifacts = ArtifactStore(artifact_root.resolve(strict=True))
    database = tmp_path / "draft.sqlite3"
    with ClassificationDraftStore.create(
        database,
        draft_id="dataset:worker",
        name="Worker",
    ) as store:
        store.add_classes(
            (
                ImageClassDefinition("class:red", "Red", "#ef4444"),
                ImageClassDefinition("class:blue", "Blue", "#3b82f6"),
            ),
            expected_revision=store.revision,
        )
        samples = []
        for index in range(10):
            source = tmp_path / f"image-{index}.png"
            image = QImage(32, 32, QImage.Format.Format_RGB32)
            image.fill(QColor("#dd2222" if index < 5 else "#2244dd"))
            image.setPixelColor(index, index, QColor.fromRgb(index, 255 - index, 17))
            assert image.save(str(source), "PNG")
            artifact = artifacts.write_file(
                f"datasets/worker/media/{index}.png",
                source.resolve(strict=True),
                media_type="image/png",
                file_ext="png",
                producer="test.classification_worker",
            )
            samples.append(
                ImageSampleImport(
                    sample_id=f"sample:{index}",
                    artifact=artifact,
                    width=32,
                    height=32,
                    original_name=source.name,
                    source_kind=MediaSourceKind.FILE,
                    source_ref=f"file:test:{index}",
                    initial_class_id=("class:red" if index < 5 else "class:blue"),
                )
            )
        store.add_samples(samples, expected_revision=store.revision)
        revision = store.revision

    frozen = freeze_classification_version(
        ClassificationVersionRequest(
            database_path=str(database),
            artifact_root=str(artifact_root),
            dataset_token="worker",
            expected_revision=revision,
            validation_fraction=0.34,
            test_fraction=0.1,
            seed=7,
        )
    )
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    base = run_base_preparation(
        {
            "format": BASE_PREPARATION_SPEC_FORMAT,
            "output_dir": str(output_dir),
            "architecture": "mobilenet_v3_small",
            "pretrained": False,
            "class_count": len(frozen.class_ids),
            "image_size": 64,
            "seed": 7,
            "requested_device": "cpu",
        }
    )
    experiment = publish_vision_experiment(
        VisionExperimentRequest(
            task_ref="classification.single_label.v1",
            artifact_root=str(artifact_root),
            run_token="test-worker",
            run_id="run:test-worker",
            dataset_version_ref=frozen.version_ref,
            dataset_version_digest=frozen.version_digest,
            training_view_ref=frozen.training_view_ref,
            training_view_digest=frozen.training_view_digest,
            split_ref=frozen.split_ref,
            split_digest=frozen.split_digest,
            architecture="mobilenet_v3_small",
            pretrained=False,
            base_checkpoint_path=str(base["checkpoint_path"]),
            torch_version=str(base["torch_version"]),
            backend_ref="backend:torchvision",
            backend_version=str(base["torchvision_version"]),
            python_version=str(base["python_version"]),
            resolved_device=str(base["resolved_device"]),
            upstream_weights_digest=None,
            upstream_weights_filename=None,
            epochs=1,
            batch_size=5,
            learning_rate=0.001,
            image_size=64,
            seed=7,
            augmentation=True,
        )
    )
    preview = run_preprocessing_preview(
        {
            "format": PREPROCESSING_PREVIEW_SPEC_FORMAT,
            "artifact_root": str(artifact_root),
            "experiment_spec_ref": experiment.experiment_ref,
            "experiment_spec_digest": experiment.experiment_digest,
            "architecture": "mobilenet_v3_small",
            "output_dir": str(output_dir),
            "preview_seed": 17,
            "max_samples": 3,
        }
    )
    assert preview["format"] == PREPROCESSING_PREVIEW_RESULT_FORMAT
    assert preview["experiment_spec_digest"] == experiment.experiment_digest
    assert [item["kind"] for item in preview["operations"]] == [
        "random_resized_crop",
        "color_jitter",
    ]
    assert 1 <= len(preview["items"]) <= 3
    for item in preview["items"]:
        source_preview = Path(item["source_image_path"])
        transformed_preview = Path(item["transformed_image_path"])
        assert source_preview.is_file()
        assert transformed_preview.is_file()
        assert item["display_size"] == [64, 64]

    training_spec = {
        "format": WORKER_SPEC_FORMAT,
        "run_id": "run:test-worker",
        "attempt_id": "attempt:test-worker",
        "artifact_root": str(artifact_root),
        "experiment_spec_ref": experiment.experiment_ref,
        "experiment_spec_digest": experiment.experiment_digest,
        "dataset_version_ref": frozen.version_ref,
        "dataset_version_digest": frozen.version_digest,
        "training_view_ref": frozen.training_view_ref,
        "training_view_digest": frozen.training_view_digest,
        "base_model_ref": experiment.base_model_ref,
        "base_model_digest": experiment.base_model_digest,
        "output_dir": str(output_dir),
        "architecture": "mobilenet_v3_small",
        "epochs": 1,
        "batch_size": 5,
        "learning_rate": 0.001,
        "image_size": 64,
        "seed": 7,
        "device": "cpu",
        "augmentation": True,
        "max_output_bytes": experiment.max_output_bytes,
        "class_ids": list(frozen.class_ids),
        "class_names": list(frozen.class_names),
        "resume_checkpoint_ref": None,
        "resume_checkpoint_digest": None,
    }
    metrics = run_training(training_spec)

    assert (output_dir / "best-model.pt").is_file()
    assert (output_dir / "metrics.json").is_file()
    assert 0.0 <= float(metrics["accuracy"]) <= 1.0
    assert 0.0 <= float(metrics["macro_f1"]) <= 1.0
    assert metrics["training_sample_count"] == frozen.train_sample_count
    assert metrics["validation_sample_count"] == frozen.validation_sample_count

    checkpoint = load_resume_checkpoint_metadata(
        output_dir=output_dir,
        attempt_id="attempt:test-worker",
        expected_task_ref="classification.single_label.v1",
        expected_run_id="run:test-worker",
        expected_experiment_spec_ref=experiment.experiment_ref,
        expected_experiment_spec_digest=experiment.experiment_digest,
    )
    published_checkpoint = artifacts.write_file(
        "experiments/runs/test-worker/checkpoints/resume.pt",
        checkpoint.checkpoint_path,
        expected_source_digest=checkpoint.checkpoint_digest,
        file_ext="pt",
        producer="test.classification_worker.resume",
    )
    resumed_metrics = run_training(
        {
            **training_spec,
            "attempt_id": "attempt:test-worker-resumed",
            "resume_checkpoint_ref": published_checkpoint.artifact_ref,
            "resume_checkpoint_digest": published_checkpoint.content_sha256,
        }
    )

    assert resumed_metrics == metrics

    published_result = publish_training_result(
        TrainingResultPublicationRequest(
            artifact_root=str(artifact_root),
            work_dir=str(output_dir),
            run_token="test-worker",
            run_id="run:test-worker",
            task_ref="classification.single_label.v1",
            draft_id="dataset:classification-worker",
            draft_revision=1,
            experiment_spec_ref=experiment.experiment_ref,
            experiment_spec_digest=experiment.experiment_digest,
            base_model_ref=experiment.base_model_ref,
            base_model_digest=experiment.base_model_digest,
            architecture="mobilenet_v3_small",
            backend_ref="backend:torchvision",
            pretrained=False,
            epochs=1,
                batch_size=5,
            learning_rate=0.001,
            image_size=64,
            validation_fraction=0.2,
            test_fraction=0.1,
            seed=7,
            augmentation=True,
            requested_device="cpu",
            dataset_version_ref=frozen.version_ref,
            dataset_version_digest=frozen.version_digest,
            parent_dataset_version_ref=None,
            dataset_version_diff_ref=None,
            dataset_version_diff_digest=None,
            version_diff_summary=(),
            class_ids=frozen.class_ids,
            class_names=frozen.class_names,
            execution=TrainingExecutionEvidence(
                executor="local",
                world_size=1,
                batch_size_semantics="per_worker",
                    per_worker_batch_size=5,
                    effective_global_batch_size=5,
            ),
        )
    )
    frozen_observation = evaluate_frozen_candidate_locally(
        FrozenEvaluationSpec(
            artifact_root=str(artifact_root.resolve(strict=True)),
            dataset_version_ref=frozen.version_ref,
            dataset_version_digest=frozen.version_digest,
            candidate_ref=published_result.result.candidate_manifest_ref,
            candidate_digest=published_result.result.candidate_manifest_digest,
            expected_validation_sample_count=frozen.validation_sample_count,
            loss_tolerance=0.000001,
            batch_size=2,
        )
    )

    assert frozen_observation.execution.executor == "local"
    assert frozen_observation.validation_sample_count == (
        frozen.validation_sample_count
    )
    assert frozen_observation.validation_sample_count == (
        metrics["validation_sample_count"]
    )
    assert frozen_observation.confusion_matrix == tuple(
        tuple(int(value) for value in row) for row in metrics["confusion_matrix"]
    )
    assert (
        abs(frozen_observation.validation_loss - float(metrics["validation_loss"]))
        <= 0.000001
    )
    assert sum(sum(row) for row in frozen_observation.confusion_matrix) == (
        frozen.validation_sample_count
    )
    assert frozen_observation.checkpoint_digest == (
        published_result.result.checkpoint_digest
    )
    final_spec = prepare_final_evaluation(
        FinalEvaluationRequest(
            artifact_root=str(artifact_root),
            source_run_id="run:test-worker",
            candidate_manifest_ref=(published_result.result.candidate_manifest_ref),
            candidate_manifest_digest=(
                published_result.result.candidate_manifest_digest
            ),
            device="cpu",
        )
    )
    final_worker_result = run_final_evaluation(
        {
            "format": FINAL_EVALUATION_WORKER_SPEC_FORMAT,
            "artifact_root": str(artifact_root),
            "evaluation_spec_ref": final_spec.spec_ref,
            "evaluation_spec_digest": final_spec.spec_digest,
        }
    )
    final_result = publish_final_evaluation_result(
        final_spec,
        final_worker_result,
        artifact_root=artifact_root,
    )

    assert final_result.test_sample_count == frozen.test_sample_count == 2
    assert final_result.primary_metric_ref == "metric:accuracy"
    assert 0.0 <= float(dict(final_result.metrics)["accuracy"]) <= 1.0
    assert artifacts.current_digest(final_result.result_ref) == (
        final_result.result_digest
    )
