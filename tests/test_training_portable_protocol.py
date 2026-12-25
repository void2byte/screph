from __future__ import annotations

import json
from pathlib import Path

import pytest

from project_core import ArtifactStore, canonical_json_bytes
from training_experiments.portable_training import (
    export_training_job_bundle,
    import_training_result,
    materialize_training_job,
    publish_training_result_manifest,
    read_training_job_bundle,
)
from training_experiments.execution import TrainingExecutionEvidence
from training_experiments.result_publication import (
    TrainingResultPublicationRequest,
    publish_training_result,
    training_result_publication_request_from_document,
    training_result_publication_request_to_document,
)
from training_experiments.training_output_verification import (
    write_training_output_verification,
)


def _portable_input(tmp_path: Path):
    artifacts = ArtifactStore(tmp_path / "source-artifacts")
    image = artifacts.write_bytes("media/source.png", b"image-bytes")
    augmentation = artifacts.write_json(
        "experiments/input/augmentation.json", {"enabled": True, "operations": []}
    )
    training_view = artifacts.write_bytes(
        "datasets/version/training-view.jsonl",
        (
            json.dumps(
                {
                    "sample_id": "sample:1",
                    "artifact_ref": image.artifact_ref,
                    "content_sha256": image.content_sha256,
                    "class_id": "class:a",
                    "class_index": 0,
                    "split": "train",
                }
            )
            + "\n"
            + json.dumps(
                {
                    "sample_id": "sample:2",
                    "artifact_ref": image.artifact_ref,
                    "content_sha256": image.content_sha256,
                    "class_id": "class:b",
                    "class_index": 1,
                    "split": "validation",
                }
            )
            + "\n"
        ).encode("utf-8"),
    )
    dataset = artifacts.write_json(
        "datasets/version/root.json",
        {
            "media_ref": image.artifact_ref,
            "media_digest": image.content_sha256,
        },
    )
    base = artifacts.write_bytes("experiments/input/base-model.pt", b"base")
    experiment = artifacts.write_json(
        "experiments/input/spec.json",
        {
            "run_id": "run:" + "a" * 32,
            "task_ref": "classification.single_label.v1",
            "dataset_version_ref": dataset.artifact_ref,
            "dataset_version_digest": dataset.content_sha256,
            "training_data_view": {
                "materialization_ref": training_view.artifact_ref,
                "materialization_digest": training_view.content_sha256,
            },
            "base_model": {
                "artifact_ref": base.artifact_ref,
                "content_sha256": base.content_sha256,
            },
            "backend": {
                "backend_ref": "backend:torchvision",
                "backend_version": "0.21.0",
            },
            "recipe": {
                "augmentation_recipe_ref": augmentation.artifact_ref,
                "augmentation_recipe_digest": augmentation.content_sha256,
                "image_size_px": 224,
            },
        },
    )
    run_id = "run:" + "a" * 32
    attempt_id = "attempt:" + "b" * 32
    worker = {
        "format": "screph.classification-training-worker.v1",
        "run_id": run_id,
        "attempt_id": attempt_id,
        "artifact_root": str(artifacts.root_dir),
        "experiment_spec_ref": experiment.artifact_ref,
        "experiment_spec_digest": experiment.content_sha256,
        "dataset_version_ref": dataset.artifact_ref,
        "dataset_version_digest": dataset.content_sha256,
        "training_view_ref": training_view.artifact_ref,
        "training_view_digest": training_view.content_sha256,
        "base_model_ref": base.artifact_ref,
        "base_model_digest": base.content_sha256,
        "output_dir": str(tmp_path / "work"),
        "architecture": "resnet18",
        "epochs": 2,
        "batch_size": 4,
        "learning_rate": 0.001,
        "image_size": 224,
        "seed": 42,
        "device": "cpu",
        "augmentation": True,
        "max_output_bytes": 1024 * 1024,
        "class_ids": ["class:a", "class:b"],
        "class_names": ["A", "B"],
        "resume_checkpoint_ref": None,
        "resume_checkpoint_digest": None,
    }
    work = tmp_path / "work"
    work.mkdir()
    worker_path = work / "worker-spec.json"
    worker_path.write_bytes(canonical_json_bytes(worker))
    execution = TrainingExecutionEvidence(
        executor="ray",
        world_size=2,
        batch_size_semantics="per_worker",
        per_worker_batch_size=4,
        effective_global_batch_size=8,
    )
    publication = TrainingResultPublicationRequest(
        artifact_root=str(artifacts.root_dir),
        work_dir=str(work),
        run_token="a" * 32,
        run_id=run_id,
        task_ref="classification.single_label.v1",
        draft_id="dataset:portable-test",
        draft_revision=1,
        experiment_spec_ref=experiment.artifact_ref,
        experiment_spec_digest=experiment.content_sha256,
        base_model_ref=base.artifact_ref,
        base_model_digest=base.content_sha256,
        architecture="resnet18",
        backend_ref="backend:torchvision",
        pretrained=False,
        epochs=2,
        batch_size=4,
        learning_rate=0.001,
        image_size=224,
        validation_fraction=0.2,
        test_fraction=0.1,
        seed=42,
        augmentation=True,
        requested_device="cpu",
        dataset_version_ref=dataset.artifact_ref,
        dataset_version_digest=dataset.content_sha256,
        parent_dataset_version_ref=None,
        dataset_version_diff_ref=None,
        dataset_version_diff_digest=None,
        version_diff_summary=(),
        class_ids=("class:a", "class:b"),
        class_names=("A", "B"),
        execution=execution,
    )
    return artifacts, worker_path, publication, execution


def test_training_publication_requires_exact_source_and_split_signature(
    tmp_path: Path,
) -> None:
    _artifacts, _worker_path, publication, _execution = _portable_input(tmp_path)
    document = training_result_publication_request_to_document(publication)

    assert training_result_publication_request_from_document(document) == publication

    for field, invalid_value in (
        ("draft_revision", True),
        ("validation_fraction", "0.2"),
        ("test_fraction", None),
    ):
        invalid_document = {**document, field: invalid_value}
        with pytest.raises((TypeError, ValueError), match=field):
            training_result_publication_request_from_document(invalid_document)


def test_training_job_bundle_is_atomic_portable_and_self_contained(
    tmp_path: Path,
) -> None:
    _artifacts, worker_path, publication, execution = _portable_input(tmp_path)
    exchange = tmp_path / "exchange"
    exchange.mkdir()
    bundle = export_training_job_bundle(
        worker_spec_path=worker_path,
        publication=publication,
        destination=exchange / "job",
    )

    assert bundle.worker_spec["artifact_root"] == "artifacts"
    assert bundle.worker_spec["output_dir"] == "work"
    refs = {item[0] for item in bundle.artifacts}
    assert "media/source.png" in refs
    assert "experiments/input/augmentation.json" in refs
    assert not tuple(bundle.root.rglob("*.sqlite3"))
    assert not tuple(exchange.glob(".job.tmp-*"))

    materialized = materialize_training_job(
        bundle.root,
        exchange / "execution",
        execution=execution,
    )
    materialized_spec = json.loads(
        materialized.worker_spec_path.read_text(encoding="utf-8")
    )
    assert Path(materialized_spec["artifact_root"]).is_absolute()
    assert Path(materialized_spec["output_dir"]).is_absolute()
    assert materialized.publication.execution == execution


def test_training_job_bundle_rejects_tampered_artifact(tmp_path: Path) -> None:
    _artifacts, worker_path, publication, _execution = _portable_input(tmp_path)
    exchange = tmp_path / "exchange"
    exchange.mkdir()
    bundle = export_training_job_bundle(
        worker_spec_path=worker_path,
        publication=publication,
        destination=exchange / "job",
    )
    (bundle.root / "artifacts" / "media" / "source.png").write_bytes(b"changed")
    with pytest.raises(ValueError, match="invalid|digest differs"):
        read_training_job_bundle(bundle.root)


def test_training_job_bundle_rejects_non_integer_artifact_size(
    tmp_path: Path,
) -> None:
    _artifacts, worker_path, publication, _execution = _portable_input(tmp_path)
    exchange = tmp_path / "exchange"
    exchange.mkdir()
    bundle = export_training_job_bundle(
        worker_spec_path=worker_path,
        publication=publication,
        destination=exchange / "job",
    )
    manifest_path = bundle.root / "training-job.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["artifacts"][0]["size_bytes"] = str(manifest["artifacts"][0]["size_bytes"])
    manifest_path.write_bytes(canonical_json_bytes(manifest))

    with pytest.raises(ValueError, match="size must be int"):
        read_training_job_bundle(bundle.root)


def test_training_job_export_rejects_missing_digest_bound_transitive_artifact(
    tmp_path: Path,
) -> None:
    artifacts, worker_path, publication, _execution = _portable_input(tmp_path)
    artifacts.resolve_ref("media/source.png").unlink()
    exchange = tmp_path / "exchange"
    exchange.mkdir()

    with pytest.raises(RuntimeError, match="Referenced artifact is missing"):
        export_training_job_bundle(
            worker_spec_path=worker_path,
            publication=publication,
            destination=exchange / "job",
        )
    assert not (exchange / "job").exists()


def test_portable_result_imports_existing_run_output_without_second_metric_schema(
    tmp_path: Path,
) -> None:
    artifacts, worker_path, publication, execution = _portable_input(tmp_path)
    exchange = tmp_path / "exchange"
    exchange.mkdir()
    job = export_training_job_bundle(
        worker_spec_path=worker_path,
        publication=publication,
        destination=exchange / "job",
    )
    work = Path(publication.work_dir)
    torch = pytest.importorskip("torch")
    state_dict = {"weight": torch.ones(2, 2)}
    checkpoint_path = work / "best-model.pt"
    torch.save(
        {
            "format": "screph.torchvision-classifier.v1",
            "backend_ref": "backend:torchvision",
            "backend_version": "0.21.0",
            "architecture": "resnet18",
            "class_ids": ["class:a", "class:b"],
            "class_names": ["A", "B"],
            "image_size": 224,
            "experiment_spec_ref": publication.experiment_spec_ref,
            "experiment_spec_digest": publication.experiment_spec_digest,
            "state_dict": state_dict,
        },
        checkpoint_path,
    )
    metrics_path = work / "metrics.json"
    metrics_path.write_bytes(
        canonical_json_bytes(
            {
                "task_ref": "classification.single_label.v1",
                "backend_ref": "backend:torchvision",
                "backend_version": "0.21.0",
                "epoch": 2,
                "training_sample_count": 1,
                "validation_sample_count": 1,
                "train_loss": 0.4,
                "validation_loss": 0.5,
                "accuracy": 0.75,
                "macro_f1": 0.7,
                "class_names": ["A", "B"],
                "errors": [],
            }
        )
    )
    write_training_output_verification(
        torch_module=torch,
        spec={
            "architecture": "resnet18",
            "class_ids": ["class:a", "class:b"],
            "class_names": ["A", "B"],
            "image_size": 224,
            "experiment_spec_ref": publication.experiment_spec_ref,
            "experiment_spec_digest": publication.experiment_spec_digest,
        },
        checkpoint_path=checkpoint_path,
        metrics_path=metrics_path,
        task_ref="classification.single_label.v1",
        backend_ref="backend:torchvision",
        backend_version="0.21.0",
        expected_state_dict=state_dict,
        training_sample_count=1,
        validation_sample_count=1,
    )
    published = publish_training_result(publication)
    portable = publish_training_result_manifest(
        job=job,
        destination=exchange / "result",
        execution=execution,
        status="completed",
        artifact_root=artifacts.root_dir,
        published=published,
    )
    result_document = json.loads(
        (portable.root / "training-result.json").read_text(encoding="utf-8")
    )
    assert "metrics" not in result_document
    assert result_document["output_manifest_ref"] == published.output_manifest_ref

    imported_store = ArtifactStore(tmp_path / "imported-artifacts")
    for ref, digest, size in job.artifacts:
        imported_store.write_file(
            ref,
            job.root.joinpath("artifacts", *ref.split("/")),
            expected_source_digest=digest,
            max_bytes=size,
        )
    imported = import_training_result(
        portable.root,
        expected_job=job,
        artifact_root=imported_store.root_dir,
    )
    assert imported.run_id == publication.run_id
    assert dict(imported.metrics)["accuracy"] == 0.75
    assert dict(imported.execution)["world_size"] == 2


def test_distributed_bundle_rejects_resume_before_creating_destination(
    tmp_path: Path,
) -> None:
    artifacts, worker_path, publication, _execution = _portable_input(tmp_path)
    worker = json.loads(worker_path.read_text(encoding="utf-8"))
    checkpoint = artifacts.write_bytes("experiments/input/resume.pt", b"checkpoint")
    worker["resume_checkpoint_ref"] = checkpoint.artifact_ref
    worker["resume_checkpoint_digest"] = checkpoint.content_sha256
    worker_path.write_bytes(canonical_json_bytes(worker))
    exchange = tmp_path / "exchange"
    exchange.mkdir()
    destination = exchange / "job"
    with pytest.raises(ValueError, match="resume is not supported"):
        export_training_job_bundle(
            worker_spec_path=worker_path,
            publication=publication,
            destination=destination,
        )
    assert not destination.exists()


def test_result_manifest_cannot_change_the_requested_world_size(tmp_path: Path) -> None:
    _artifacts, worker_path, publication, _execution = _portable_input(tmp_path)
    exchange = tmp_path / "exchange"
    exchange.mkdir()
    job = export_training_job_bundle(
        worker_spec_path=worker_path,
        publication=publication,
        destination=exchange / "job",
    )
    changed_execution = TrainingExecutionEvidence(
        executor="ray",
        world_size=3,
        batch_size_semantics="per_worker",
        per_worker_batch_size=4,
        effective_global_batch_size=12,
    )

    with pytest.raises(ValueError, match="execution differs"):
        publish_training_result_manifest(
            job=job,
            destination=exchange / "result",
            execution=changed_execution,
            status="failed",
            diagnostic="test",
        )
    assert not (exchange / "result").exists()
