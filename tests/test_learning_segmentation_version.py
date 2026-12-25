from __future__ import annotations

import json
from pathlib import Path

import pytest

from learning_data import (
    BinaryInstanceMask,
    ImageClassDefinition,
    ImageSampleImport,
    MediaSourceKind,
    NewSegmentationInstance,
    SegmentationDraftStore,
    SegmentationVersionError,
    SegmentationVersionRequest,
    freeze_segmentation_version,
)
from project_core import ArtifactStore, canonical_json_bytes
from training_experiments import (
    FinalEvaluationRequest,
    VisionExperimentRequest,
    prepare_final_evaluation,
    publish_vision_experiment,
)
from training_experiments.result_publication import (
    TrainingResultPublicationRequest,
    publish_training_result,
)
from training_experiments.execution import TrainingExecutionEvidence
from training_experiments.training_output_verification import (
    write_training_output_verification,
)


def _ready_draft(tmp_path: Path, *, samples_per_class: int = 2):
    artifacts = ArtifactStore(tmp_path / "artifacts")
    store = SegmentationDraftStore.create(
        tmp_path / "draft.sqlite3",
        draft_id="dataset:segmentation-version-test",
        name="Segmentation version test",
    )
    store.add_classes(
        (
            ImageClassDefinition("class:cat", "Cat", "#ef4444"),
            ImageClassDefinition("class:dog", "Dog", "#3b82f6"),
        ),
        expected_revision=store.revision,
    )
    sample_count = samples_per_class * 2
    samples = []
    for index in range(sample_count):
        artifact = artifacts.write_bytes(
            f"datasets/segmentation-version-test/media/{index}.png",
            f"image-{index}".encode("ascii"),
            media_type="image/png",
            file_ext="png",
            producer="test.segmentation_version",
        )
        samples.append(
            ImageSampleImport(
                sample_id=f"sample:{index}",
                artifact=artifact,
                width=64,
                height=48,
                original_name=f"image-{index}.png",
                source_kind=MediaSourceKind.FILE,
                source_ref=f"file:test-{index}",
            )
        )
    store.add_samples(samples, expected_revision=store.revision)
    for index in range(sample_count):
        foreground = tuple(
            y * 64 + x for y in range(6, 18) for x in range(5 + index, 20 + index)
        )
        store.add_instance(
            NewSegmentationInstance(
                instance_id=f"instance:{index}",
                sample_id=f"sample:{index}",
                class_id=("class:cat" if index < samples_per_class else "class:dog"),
                mask=BinaryInstanceMask.from_foreground_indices(
                    width=64,
                    height=48,
                    indices=foreground,
                ),
            ),
            expected_revision=store.revision,
        )
    return store, artifacts


def test_freeze_segmentation_publishes_exact_mask_artifacts(
    tmp_path: Path,
) -> None:
    store, artifacts = _ready_draft(tmp_path)
    expected_masks = {
        item.instance_id: item.mask
        for sample in store.list_samples(limit=500)
        for item in store.list_instances(sample.sample_id)
    }
    request = SegmentationVersionRequest(
        database_path=str(store.database_path),
        artifact_root=str(artifacts.root_dir),
        dataset_token="segmentation-version-test",
        expected_revision=store.revision,
        validation_fraction=0.25,
        test_fraction=0.1,
        seed=42,
    )
    store.close()

    first = freeze_segmentation_version(request)
    second = freeze_segmentation_version(request)

    assert first.sample_count == 4
    assert first.instance_count == 4
    assert first.train_sample_count == 2
    assert first.validation_sample_count == 2
    assert first.test_sample_count == 0
    assert first.test_policy == "not_created_insufficient_evidence"
    assert first.class_names == ("Cat", "Dog")
    manifest = json.loads(artifacts.resolve_ref(first.version_ref).read_text("utf-8"))
    assert manifest["task_ref"] == "segmentation.instance_masks.v1"
    assert manifest["contract_versions"]["instance_mask"] == (
        "screph.binary-instance-mask.lsb-row-major.v1"
    )
    rows = tuple(
        json.loads(line)
        for line in artifacts.resolve_ref(first.training_view_ref)
        .read_text("utf-8")
        .splitlines()
    )
    for row in rows:
        for item in row["instances"]:
            payload = artifacts.resolve_ref(item["mask_ref"]).read_bytes()
            assert artifacts.current_digest(item["mask_ref"]) == item["mask_digest"]
            assert (
                BinaryInstanceMask.from_bytes(payload)
                == expected_masks[item["instance_id"]]
            )
    assert (
        artifacts.resolve_ref(first.split_ref).read_bytes()
        == artifacts.resolve_ref(second.split_ref).read_bytes()
    )


def test_freeze_segmentation_rejects_unannotated_images(tmp_path: Path) -> None:
    store, artifacts = _ready_draft(tmp_path)
    store.delete_instance("instance:3", expected_revision=store.revision)
    request = SegmentationVersionRequest(
        database_path=str(store.database_path),
        artifact_root=str(artifacts.root_dir),
        dataset_token="segmentation-version-test",
        expected_revision=store.revision,
        validation_fraction=0.2,
        test_fraction=0.1,
        seed=7,
    )
    store.close()

    with pytest.raises(SegmentationVersionError, match="unannotated"):
        freeze_segmentation_version(request)


def test_freeze_segmentation_physically_separates_locked_test_view(
    tmp_path: Path,
) -> None:
    store, artifacts = _ready_draft(tmp_path, samples_per_class=3)
    request = SegmentationVersionRequest(
        database_path=str(store.database_path),
        artifact_root=str(artifacts.root_dir),
        dataset_token="segmentation-locked-test",
        expected_revision=store.revision,
        validation_fraction=0.2,
        test_fraction=0.1,
        seed=42,
    )
    store.close()

    frozen = freeze_segmentation_version(request)

    assert frozen.test_policy == "locked"
    assert frozen.train_sample_count == 2
    assert frozen.validation_sample_count == 2
    assert frozen.test_sample_count == 2
    training_rows = tuple(
        json.loads(line)
        for line in artifacts.resolve_ref(frozen.training_view_ref)
        .read_text("utf-8")
        .splitlines()
    )
    test_rows = tuple(
        json.loads(line)
        for line in artifacts.resolve_ref(frozen.test_view_ref)
        .read_text("utf-8")
        .splitlines()
    )
    assert {row["split"] for row in training_rows} == {"train", "validation"}
    assert {row["split"] for row in test_rows} == {"test"}
    assert {row["sample_id"] for row in training_rows}.isdisjoint(
        row["sample_id"] for row in test_rows
    )

    base_path = tmp_path / "base-model.pt"
    base_path.write_bytes(b"test base model")
    experiment = publish_vision_experiment(
        VisionExperimentRequest(
            task_ref="segmentation.instance_masks.v1",
            artifact_root=str(artifacts.root_dir),
            run_token="segmentation-final-evaluation",
            run_id="run:segmentation-final-evaluation",
            dataset_version_ref=frozen.version_ref,
            dataset_version_digest=frozen.version_digest,
            training_view_ref=frozen.training_view_ref,
            training_view_digest=frozen.training_view_digest,
            split_ref=frozen.split_ref,
            split_digest=frozen.split_digest,
            architecture="maskrcnn_resnet50_fpn",
            pretrained=False,
            base_checkpoint_path=str(base_path),
            torch_version="test",
            backend_ref="backend:torchvision",
            backend_version="test",
            python_version="test",
            resolved_device="cpu",
            upstream_weights_digest=None,
            upstream_weights_filename=None,
            epochs=1,
            batch_size=1,
            learning_rate=0.0001,
            image_size=64,
            seed=42,
            augmentation=False,
        )
    )
    work_dir = tmp_path / "worker-output"
    work_dir.mkdir()
    torch = pytest.importorskip("torch")
    state_dict = {"weight": torch.ones(2, 2)}
    checkpoint_path = work_dir / "best-model.pt"
    torch.save(
        {
            "format": "screph.torchvision-instance-segmenter.v1",
            "backend_ref": "backend:torchvision",
            "backend_version": "test",
            "architecture": "maskrcnn_resnet50_fpn",
            "class_ids": list(frozen.class_ids),
            "class_names": list(frozen.class_names),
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
                "task_ref": "segmentation.instance_masks.v1",
                "backend_ref": "backend:torchvision",
                "backend_version": "test",
                "epoch": 1,
                "training_sample_count": frozen.train_sample_count,
                "validation_sample_count": frozen.validation_sample_count,
                "mask_map50": 0.5,
                "mask_map50_95": 0.4,
                "mask_precision": 0.6,
                "mask_recall": 0.7,
                "train_loss": 0.8,
                "class_names": list(frozen.class_names),
                "errors": [],
            }
        )
    )
    write_training_output_verification(
        torch_module=torch,
        spec={
            "architecture": "maskrcnn_resnet50_fpn",
            "class_ids": list(frozen.class_ids),
            "class_names": list(frozen.class_names),
            "image_size": 64,
            "experiment_spec_ref": experiment.experiment_ref,
            "experiment_spec_digest": experiment.experiment_digest,
        },
        checkpoint_path=checkpoint_path,
        metrics_path=metrics_path,
        task_ref="segmentation.instance_masks.v1",
        backend_ref="backend:torchvision",
        backend_version="test",
        expected_state_dict=state_dict,
        training_sample_count=frozen.train_sample_count,
        validation_sample_count=frozen.validation_sample_count,
    )
    published = publish_training_result(
        TrainingResultPublicationRequest(
            artifact_root=str(artifacts.root_dir),
            work_dir=str(work_dir),
            run_token="segmentation-final-evaluation",
            run_id="run:segmentation-final-evaluation",
            task_ref="segmentation.instance_masks.v1",
            draft_id="dataset:segmentation-final-evaluation",
            draft_revision=1,
            experiment_spec_ref=experiment.experiment_ref,
            experiment_spec_digest=experiment.experiment_digest,
            base_model_ref=experiment.base_model_ref,
            base_model_digest=experiment.base_model_digest,
            architecture="maskrcnn_resnet50_fpn",
            backend_ref="backend:torchvision",
            pretrained=False,
            epochs=1,
            batch_size=1,
            learning_rate=0.0001,
            image_size=64,
            validation_fraction=0.2,
            test_fraction=0.1,
            seed=42,
            augmentation=False,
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
                per_worker_batch_size=1,
                effective_global_batch_size=1,
            ),
        )
    )
    final_evaluation = prepare_final_evaluation(
        FinalEvaluationRequest(
            artifact_root=str(artifacts.root_dir),
            source_run_id="run:segmentation-final-evaluation",
            candidate_manifest_ref=published.result.candidate_manifest_ref,
            candidate_manifest_digest=published.result.candidate_manifest_digest,
            device="cpu",
        )
    )

    assert final_evaluation.task_ref == "segmentation.instance_masks.v1"
    assert final_evaluation.test_view_ref == frozen.test_view_ref
    assert final_evaluation.test_view_digest == frozen.test_view_digest
    assert final_evaluation.test_sample_count == frozen.test_sample_count
