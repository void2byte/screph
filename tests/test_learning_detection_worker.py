from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtGui import QColor, QImage
import pytest

from learning_data import (
    DetectionDraftStore,
    DetectionVersionRequest,
    ImageClassDefinition,
    ImageSampleImport,
    MediaSourceKind,
    NewDetectionObject,
    freeze_detection_version,
)
from project_core import ArtifactStore
from training_experiments import (
    FinalEvaluationRequest,
    VisionExperimentRequest,
    prepare_final_evaluation,
    publish_final_evaluation_result,
    publish_vision_experiment,
)
from training_experiments.detection_worker import (
    ARCHITECTURE,
    BASE_CHECKPOINT_FORMAT,
    BASE_PREPARATION_SPEC_FORMAT,
    PREPROCESSING_PREVIEW_SPEC_FORMAT,
    WORKER_SPEC_FORMAT,
    _read_spec,
    run_base_preparation,
    run_preprocessing_preview,
    run_training,
)
from training_experiments.detection_metrics import evaluate_detection
from training_experiments.final_evaluation_worker import (
    FINAL_EVALUATION_WORKER_SPEC_FORMAT,
    run_final_evaluation,
)
from training_experiments.result_publication import (
    TrainingResultPublicationRequest,
    publish_training_result,
)
from training_experiments.execution import TrainingExecutionEvidence
from training_experiments.vision_preprocessing import (
    PREPROCESSING_PREVIEW_RESULT_FORMAT,
)
from visual_authoring import GeometryBounds


@pytest.mark.parametrize(
    ("architecture", "image_size"),
    (
        ("ssdlite320_mobilenet_v3_large", 320),
        ("retinanet_resnet50_fpn_v2", 64),
        ("fcos_resnet50_fpn", 64),
    ),
)
def test_detection_worker_accepts_supported_base_spec_without_loading_torch(
    tmp_path: Path,
    architecture: str,
    image_size: int,
) -> None:
    output_dir = tmp_path / "base"
    output_dir.mkdir()
    spec = {
        "format": BASE_PREPARATION_SPEC_FORMAT,
        "output_dir": str(output_dir),
        "architecture": architecture,
        "pretrained": True,
        "class_count": 2,
        "image_size": image_size,
        "seed": 23,
        "requested_device": "cpu",
    }
    spec_path = tmp_path / f"{architecture}.json"
    spec_path.write_text(json.dumps(spec), encoding="utf-8")

    assert _read_spec(spec_path) == spec


def test_detection_metric_protocol_matches_perfect_and_missed_boxes() -> None:
    truth = {
        "sample:1": {"boxes": [[0, 0, 10, 10]], "labels": [1]},
    }
    perfect = evaluate_detection(
        {
            "sample:1": {
                "boxes": [[0, 0, 10, 10]],
                "labels": [1],
                "scores": [0.9],
            }
        },
        truth,
        ("Object",),
    )
    missed = evaluate_detection(
        {"sample:1": {"boxes": [], "labels": [], "scores": []}},
        truth,
        ("Object",),
    )
    below_score_floor = evaluate_detection(
        {
            "sample:1": {
                "boxes": [[0, 0, 10, 10]],
                "labels": [1],
                "scores": [0.049],
            }
        },
        truth,
        ("Object",),
    )

    assert perfect["map50"] == pytest.approx(1.0)
    assert perfect["map50_95"] == pytest.approx(1.0)
    assert perfect["errors"] == []
    assert perfect["evaluation_protocol"] == {
        "format": "screph.detection-evaluation-protocol.v1",
        "iou_thresholds": [
            0.5,
            0.55,
            0.6,
            0.65,
            0.7,
            0.75,
            0.8,
            0.85,
            0.9,
            0.95,
        ],
        "prediction_score_floor": 0.05,
        "max_detections_per_image": 100,
        "ap_interpolation": "coco-101-point",
    }
    assert missed["map50"] == 0.0
    assert missed["errors"][0]["missed_objects"] == 1
    assert below_score_floor["map50"] == 0.0
    assert below_score_floor["errors"][0]["missed_objects"] == 1


def test_torchvision_detection_worker_trains_real_checkpoint(tmp_path: Path) -> None:
    torch = pytest.importorskip("torch")
    pytest.importorskip("torchvision")
    artifacts = ArtifactStore(tmp_path / "artifacts")
    database = tmp_path / "draft.sqlite3"
    with DetectionDraftStore.create(
        database,
        draft_id="dataset:detection-worker",
        name="Detection worker",
    ) as store:
        store.add_classes(
            (ImageClassDefinition("class:square", "Square", "#ef4444"),),
            expected_revision=store.revision,
        )
        samples = []
        for index in range(4):
            source = tmp_path / f"detection-{index}.png"
            image = QImage(64, 64, QImage.Format.Format_RGB32)
            image.fill(QColor("#20242a"))
            for x in range(16 + index, 40 + index):
                for y in range(18, 42):
                    image.setPixelColor(x, y, QColor("#f4f4f5"))
            assert image.save(str(source), "PNG")
            artifact = artifacts.write_file(
                f"datasets/detection-worker/media/{index}.png",
                source.resolve(strict=True),
                media_type="image/png",
                file_ext="png",
                producer="test.detection_worker",
            )
            samples.append(
                ImageSampleImport(
                    sample_id=f"sample:{index}",
                    artifact=artifact,
                    width=64,
                    height=64,
                    original_name=source.name,
                    source_kind=MediaSourceKind.FILE,
                    source_ref=f"file:detection-{index}",
                )
            )
        store.add_samples(samples, expected_revision=store.revision)
        for index in range(4):
            store.add_object(
                NewDetectionObject(
                    object_id=f"object:{index}",
                    sample_id=f"sample:{index}",
                    class_id="class:square",
                    bounds=GeometryBounds.from_xywh(16 + index, 18, 24, 24),
                ),
                expected_revision=store.revision,
            )
        revision = store.revision

    frozen = freeze_detection_version(
        DetectionVersionRequest(
            database_path=str(database),
            artifact_root=str(artifacts.root_dir),
            dataset_token="detection-worker",
            expected_revision=revision,
            validation_fraction=0.4,
            test_fraction=0.1,
            seed=9,
        )
    )
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    base = run_base_preparation(
        {
            "format": BASE_PREPARATION_SPEC_FORMAT,
            "output_dir": str(output_dir),
            "architecture": ARCHITECTURE,
            "pretrained": False,
            "class_count": 1,
            "image_size": 64,
            "seed": 9,
            "requested_device": "cpu",
        }
    )
    base_payload = torch.load(
        base["checkpoint_path"],
        map_location="cpu",
        weights_only=True,
    )
    assert base_payload["format"] == BASE_CHECKPOINT_FORMAT
    experiment = publish_vision_experiment(
        VisionExperimentRequest(
            task_ref="detection.axis_aligned_boxes.v1",
            artifact_root=str(artifacts.root_dir),
            run_token="detection-worker",
            run_id="run:detection-worker",
            dataset_version_ref=frozen.version_ref,
            dataset_version_digest=frozen.version_digest,
            training_view_ref=frozen.training_view_ref,
            training_view_digest=frozen.training_view_digest,
            split_ref=frozen.split_ref,
            split_digest=frozen.split_digest,
            architecture=ARCHITECTURE,
            pretrained=False,
            base_checkpoint_path=str(base["checkpoint_path"]),
            torch_version=str(base["torch_version"]),
            backend_ref="backend:torchvision",
            backend_version=str(base["torchvision_version"]),
            python_version=str(base["python_version"]),
            resolved_device="cpu",
            upstream_weights_digest=None,
            upstream_weights_filename=None,
            epochs=1,
            batch_size=2,
            learning_rate=0.0005,
            image_size=64,
            seed=9,
            augmentation=True,
        )
    )
    preview = run_preprocessing_preview(
        {
            "format": PREPROCESSING_PREVIEW_SPEC_FORMAT,
            "artifact_root": str(artifacts.root_dir),
            "experiment_spec_ref": experiment.experiment_ref,
            "experiment_spec_digest": experiment.experiment_digest,
            "architecture": ARCHITECTURE,
            "output_dir": str(output_dir),
            "preview_seed": 1,
            "max_samples": 2,
        }
    )
    assert preview["format"] == PREPROCESSING_PREVIEW_RESULT_FORMAT
    assert preview["task_ref"] == "detection.axis_aligned_boxes.v1"
    assert 1 <= len(preview["items"]) <= 2
    for item in preview["items"]:
        assert Path(item["source_image_path"]).is_file()
        assert Path(item["transformed_image_path"]).is_file()
        assert item["display_size"] == [64, 64]
    assert preview["items"][0]["horizontally_flipped"] is True
    assert preview["items"][0]["source_boxes"] != (
        preview["items"][0]["transformed_boxes"]
    )

    metrics = run_training(
        {
            "format": WORKER_SPEC_FORMAT,
            "run_id": "run:detection-worker",
            "attempt_id": "attempt:detection-worker",
            "artifact_root": str(artifacts.root_dir),
            "experiment_spec_ref": experiment.experiment_ref,
            "experiment_spec_digest": experiment.experiment_digest,
            "dataset_version_ref": frozen.version_ref,
            "dataset_version_digest": frozen.version_digest,
            "training_view_ref": frozen.training_view_ref,
            "training_view_digest": frozen.training_view_digest,
            "base_model_ref": experiment.base_model_ref,
            "base_model_digest": experiment.base_model_digest,
            "output_dir": str(output_dir),
            "architecture": ARCHITECTURE,
            "epochs": 1,
            "batch_size": 2,
            "learning_rate": 0.0005,
            "image_size": 64,
            "seed": 9,
            "device": "cpu",
            "augmentation": True,
            "max_output_bytes": experiment.max_output_bytes,
            "class_ids": list(frozen.class_ids),
            "class_names": list(frozen.class_names),
            "resume_checkpoint_ref": None,
            "resume_checkpoint_digest": None,
        }
    )

    assert (output_dir / "best-model.pt").is_file()
    assert (output_dir / "metrics.json").is_file()
    assert metrics["task_ref"] == "detection.axis_aligned_boxes.v1"
    assert 0.0 <= float(metrics["map50"]) <= 1.0
    assert 0.0 <= float(metrics["map50_95"]) <= 1.0

    published = publish_training_result(
        TrainingResultPublicationRequest(
            artifact_root=str(artifacts.root_dir),
            work_dir=str(output_dir),
            run_token="detection-worker",
            run_id="run:detection-worker",
            task_ref="detection.axis_aligned_boxes.v1",
            draft_id="dataset:detection-worker",
            draft_revision=1,
            experiment_spec_ref=experiment.experiment_ref,
            experiment_spec_digest=experiment.experiment_digest,
            base_model_ref=experiment.base_model_ref,
            base_model_digest=experiment.base_model_digest,
            architecture=ARCHITECTURE,
            backend_ref="backend:torchvision",
            pretrained=False,
            epochs=1,
            batch_size=2,
            learning_rate=0.0005,
            image_size=64,
            validation_fraction=0.2,
            test_fraction=0.1,
            seed=9,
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
                per_worker_batch_size=2,
                effective_global_batch_size=2,
            ),
        )
    )
    final_spec = prepare_final_evaluation(
        FinalEvaluationRequest(
            artifact_root=str(artifacts.root_dir),
            source_run_id="run:detection-worker",
            candidate_manifest_ref=published.result.candidate_manifest_ref,
            candidate_manifest_digest=published.result.candidate_manifest_digest,
            device="cpu",
        )
    )
    final_worker_result = run_final_evaluation(
        {
            "format": FINAL_EVALUATION_WORKER_SPEC_FORMAT,
            "artifact_root": str(artifacts.root_dir),
            "evaluation_spec_ref": final_spec.spec_ref,
            "evaluation_spec_digest": final_spec.spec_digest,
        }
    )
    final_result = publish_final_evaluation_result(
        final_spec,
        final_worker_result,
        artifact_root=artifacts.root_dir,
    )

    assert final_result.test_sample_count == frozen.test_sample_count == 1
    assert final_result.primary_metric_ref == "metric:map50"
    assert 0.0 <= float(dict(final_result.metrics)["map50"]) <= 1.0
