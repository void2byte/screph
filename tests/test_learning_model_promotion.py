from __future__ import annotations

import json
from pathlib import Path

import pytest

from project_core import ArtifactStore
from training_experiments import (
    MODEL_EVALUATION_EVIDENCE_FORMAT,
    MODEL_EXPORT_FORMAT,
    ModelPromotionRequest,
    export_promoted_model,
    load_promoted_model_catalog,
    promote_candidate,
    set_active_promoted_model,
)
from training_experiments.model_checkpoint_contract import CANDIDATE_FORMAT
from training_experiments.training_output_verification import (
    write_training_output_verification,
)


from tests.learning_training_fixtures import freeze_synthetic_dataset


def _verified_candidate(
    tmp_path: Path,
    artifacts: ArtifactStore,
    *,
    token: str,
    task_ref: str,
    architecture: str,
    checkpoint_format: str,
):
    torch = pytest.importorskip("torch")
    prefix = f"experiments/runs/{token}"
    dataset_version, _summary = freeze_synthetic_dataset(tmp_path, artifacts, token=token, task_ref=task_ref)
    class_ids = ["class:cat", "class:dog"]
    class_names = ["Cat", "Dog"]
    work_dir = tmp_path / f"work-{token}"
    work_dir.mkdir()
    from training_experiments import VisionExperimentRequest, publish_vision_experiment
    prepared = work_dir / "prepared-base.pt"
    prepared.write_bytes(b"initialized model")
    experiment_spec = publish_vision_experiment(VisionExperimentRequest(
        task_ref=task_ref, artifact_root=str(artifacts.root_dir), run_token=token, run_id="run:" + token,
        dataset_version_ref=dataset_version.version_ref, dataset_version_digest=dataset_version.version_digest,
        training_view_ref=dataset_version.training_view_ref, training_view_digest=dataset_version.training_view_digest,
        split_ref=dataset_version.split_ref, split_digest=dataset_version.split_digest,
        architecture=architecture, pretrained=False, base_checkpoint_path=str(prepared),
        torch_version="2.7.0+cpu", backend_ref="backend:torchvision", backend_version="0.22.0+cpu",
        python_version="3.12.10", resolved_device="cpu", upstream_weights_digest=None,
        upstream_weights_filename=None, epochs=2, batch_size=2, learning_rate=.001,
        image_size=224, seed=7, augmentation=False,
    ))
    state_dict = {"weight": torch.ones(2, 2)}
    checkpoint_path = work_dir / "best-model.pt"
    torch.save(
        {
            "format": checkpoint_format,
            "backend_ref": "backend:torchvision",
            "backend_version": "0.22.0+cpu",
            "architecture": architecture,
            "class_ids": class_ids,
            "class_names": class_names,
            "image_size": 224,
            "experiment_spec_ref": experiment_spec.experiment_ref,
            "experiment_spec_digest": experiment_spec.experiment_digest,
            "state_dict": state_dict,
        },
        checkpoint_path,
    )
    metric_values = {
        "classification.single_label.v1": {
            "accuracy": 0.8,
            "macro_f1": 0.75,
            "validation_loss": 0.4,
        },
        "detection.axis_aligned_boxes.v1": {
            "map50": 0.7,
            "map50_95": 0.5,
            "precision": 0.75,
            "recall": 0.65,
        },
        "segmentation.instance_masks.v1": {
            "mask_map50": 0.65,
            "mask_map50_95": 0.45,
            "mask_precision": 0.7,
            "mask_recall": 0.6,
        },
    }[task_ref]
    metrics_payload = {
        "task_ref": task_ref,
        "backend_ref": "backend:torchvision",
        "backend_version": "0.22.0+cpu",
        "epoch": 2,
        "training_sample_count": 4,
        "validation_sample_count": 2,
        "train_loss": 0.3,
        **metric_values,
        "class_names": class_names,
        "device": "cpu",
        "python_version": "3.12.10",
        "torch_version": "2.7.0+cpu",
        "torchvision_version": "0.22.0+cpu",
        "errors": [{"sample_id": "sample:validation-error"}],
    }
    metrics_path = work_dir / "metrics.json"
    metrics_path.write_text(
        json.dumps(metrics_payload, sort_keys=True, separators=(",", ":")),
        encoding="utf-8",
    )
    receipt_path = write_training_output_verification(
        torch_module=torch,
        spec={
            "architecture": architecture,
            "class_ids": class_ids,
            "class_names": class_names,
            "image_size": 224,
            "experiment_spec_ref": experiment_spec.experiment_ref,
            "experiment_spec_digest": experiment_spec.experiment_digest,
        },
        checkpoint_path=checkpoint_path,
        metrics_path=metrics_path,
        task_ref=task_ref,
        backend_ref="backend:torchvision",
        backend_version="0.22.0+cpu",
        expected_state_dict=state_dict,
        training_sample_count=4,
        validation_sample_count=2,
    )
    checkpoint = artifacts.write_file(
        f"{prefix}/best-model.pt",
        checkpoint_path,
        file_ext="pt",
        producer="test.model_promotion",
    )
    metrics = artifacts.write_file(
        f"{prefix}/metrics.json",
        metrics_path,
        file_ext="json",
        producer="test.model_promotion",
    )
    candidate = artifacts.write_json(
        f"{prefix}/candidate-model.json",
        {
            "format": CANDIDATE_FORMAT,
            "run_id": f"run:{token}",
            "task_ref": task_ref,
            "architecture": architecture,
            "backend_ref": "backend:torchvision",
            "backend_version": "0.22.0+cpu",
            "pretrained": False,
            "recipe": {
                "epochs": 2,
                "batch_size": 2,
                "learning_rate": 0.001,
                "image_size": 224,
                "seed": 7,
                "augmentation": False,
                "requested_device": "cpu",
            },
            "experiment_spec_ref": experiment_spec.experiment_ref,
            "experiment_spec_digest": experiment_spec.experiment_digest,
            "base_model_ref": experiment_spec.base_model_ref,
            "base_model_digest": experiment_spec.base_model_digest,
            "dataset_version_ref": dataset_version.version_ref,
            "dataset_version_digest": dataset_version.version_digest,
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
                "per_worker_batch_size": 2,
                "effective_global_batch_size": 2,
            },
            "class_ids": class_ids,
            "class_names": class_names,
            "created_at": "2026-08-23T10:00:00Z",
        },
        producer="test.model_promotion",
    )
    return candidate, checkpoint, dataset_version


def test_candidate_promotion_creates_model_card_and_portable_bundle(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    artifact_root = tmp_path / "artifacts"
    artifact_root.mkdir()
    artifacts = ArtifactStore(artifact_root.resolve(strict=True))
    candidate, checkpoint, dataset_version = _verified_candidate(
        tmp_path,
        artifacts,
        token="test",
        task_ref="classification.single_label.v1",
        architecture="mobilenet_v3_small",
        checkpoint_format="screph.torchvision-classifier.v1",
    )

    promoted = promote_candidate(
        ModelPromotionRequest(
            artifact_root=str(artifact_root),
            candidate_manifest_ref=candidate.artifact_ref,
            candidate_manifest_digest=candidate.content_sha256,
            name="Cats and dogs",
            model_description="",
            intended_use="",
            confidence_threshold=0.6,
            note="Reviewed validation errors.",
        )
    )

    manifest = json.loads(
        artifacts.resolve_ref(promoted.manifest_ref).read_text("utf-8")
    )
    card = json.loads(
        artifacts.resolve_ref(promoted.model_card_ref).read_text("utf-8")
    )
    assert manifest["checkpoint_ref"] == checkpoint.artifact_ref
    assert card["intended_use"] == ""
    assert "limitations_acknowledged" not in card
    assert card["known_limitations"]
    application_profile = artifacts.load_json(promoted.application_profile_ref)
    assert application_profile["model_description"] == ""
    assert card["license_evidence"]["base_weights"].startswith("none")
    assert card["license_evidence"]["trained_output"] == (
        "project-owned output; review dataset obligations separately"
    )
    assert card["evaluation_status"] == "validation_only_prototype"
    validation_evidence = json.loads(
        artifacts.resolve_ref(promoted.evaluation_evidence_ref).read_text("utf-8")
    )
    assert validation_evidence["format"] == MODEL_EVALUATION_EVIDENCE_FORMAT
    assert validation_evidence["purpose"] == "validation_diagnostic"
    assert "errors" not in validation_evidence["metrics"]
    catalog = load_promoted_model_catalog(
        artifact_root,
        task_ref="classification.single_label.v1",
    )
    assert catalog.active_model_id == promoted.model_id
    assert catalog.models == (promoted,)
    assert promoted.confidence_threshold == 0.6

    with monkeypatch.context() as patch:
        patch.setattr(
            "training_experiments.model_promotion.create_model_application_profile",
            lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("injected")),
        )
        with pytest.raises(RuntimeError, match="injected"):
            promote_candidate(
                ModelPromotionRequest(
                    artifact_root=str(artifact_root),
                    candidate_manifest_ref=candidate.artifact_ref,
                    candidate_manifest_digest=candidate.content_sha256,
                    name="Interrupted publication",
                    model_description="A deliberately interrupted test model.",
                    intended_use="Exercise the publication boundary.",
                    confidence_threshold=0.5,
                    note="Injected failure.",
                )
            )
    # Pre-commit artifacts are harmless: readers see only the complete model.
    assert load_promoted_model_catalog(
        artifact_root,
        task_ref="classification.single_label.v1",
    ).models == (promoted,)

    detection_candidate, _detection_checkpoint, _detection_dataset = (
        _verified_candidate(
            tmp_path,
            artifacts,
            token="detection",
            task_ref="detection.axis_aligned_boxes.v1",
            architecture="fasterrcnn_mobilenet_v3_large_320_fpn",
            checkpoint_format="screph.torchvision-detector.v1",
        )
    )
    promoted_detection = promote_candidate(
        ModelPromotionRequest(
            artifact_root=str(artifact_root),
            candidate_manifest_ref=detection_candidate.artifact_ref,
            candidate_manifest_digest=detection_candidate.content_sha256,
            name="Object detector",
            model_description="Locates the reviewed object classes in an image.",
            intended_use="Find reviewed objects in local images.",
            confidence_threshold=0.5,
            note="Reviewed detection errors.",
        )
    )
    detection_catalog = load_promoted_model_catalog(
        artifact_root,
        task_ref="detection.axis_aligned_boxes.v1",
    )
    assert detection_catalog.active_model_id == promoted_detection.model_id
    assert detection_catalog.models == (promoted_detection,)
    assert load_promoted_model_catalog(
        artifact_root,
        task_ref="classification.single_label.v1",
    ).models == (promoted,)

    segmentation_candidate, _segmentation_checkpoint, _segmentation_dataset = (
        _verified_candidate(
            tmp_path,
            artifacts,
            token="segmentation",
            task_ref="segmentation.instance_masks.v1",
            architecture="maskrcnn_resnet50_fpn",
            checkpoint_format="screph.torchvision-instance-segmenter.v1",
        )
    )
    promoted_segmentation = promote_candidate(
        ModelPromotionRequest(
            artifact_root=str(artifact_root),
            candidate_manifest_ref=segmentation_candidate.artifact_ref,
            candidate_manifest_digest=segmentation_candidate.content_sha256,
            name="Instance segmenter",
            model_description="Produces instance masks for reviewed object classes.",
            intended_use="Find precise reviewed object masks in local images.",
            confidence_threshold=0.5,
            note="Reviewed mask errors.",
        )
    )
    segmentation_catalog = load_promoted_model_catalog(
        artifact_root,
        task_ref="segmentation.instance_masks.v1",
    )
    assert segmentation_catalog.active_model_id == promoted_segmentation.model_id
    assert segmentation_catalog.models == (promoted_segmentation,)
    assert artifacts.current_digest("models/active-segmentation.json") is not None

    test_view = artifacts.write_bytes(
        "datasets/test/versions/v1/classification-locked-test-view.jsonl",
        b'{"sample_id":"sample:test","split":"test"}\n',
        file_ext="jsonl",
        producer="test.model_promotion",
    )
    evaluation_spec = artifacts.write_json(
        "evaluations/runs/test/evaluation-spec.json",
        {
            "format": "screph.image-final-evaluation-spec.v1",
            "purpose": "final_test",
            "evaluation_id": "evaluation:test",
            "source_run_id": "run:test",
            "task_ref": "classification.single_label.v1",
            "candidate_manifest_ref": candidate.artifact_ref,
            "candidate_manifest_digest": candidate.content_sha256,
            "dataset_version_ref": dataset_version.version_ref,
            "dataset_version_digest": dataset_version.version_digest,
            "test_view_ref": test_view.artifact_ref,
            "test_view_digest": test_view.content_sha256,
            "test_sample_count": 4,
            "device": "cpu",
            "metric_protocol_ref": "metric-protocol:classification-v1",
            "metric_protocol_version": "1.0.0",
            "primary_metric_ref": "metric:accuracy",
        },
        producer="test.model_promotion",
    )
    exposure = artifacts.write_json(
        "evaluations/runs/test/test-exposure.json",
        {"format": "screph.locked-test-exposure.v1"},
        producer="test.model_promotion",
    )
    final_metrics = artifacts.write_json(
        "evaluations/runs/test/metrics.json",
        {
            "format": "screph.image-final-evaluation-metrics.v1",
            "evaluation_id": "evaluation:test",
            "purpose": "final_test",
            "test_sample_count": 4,
            "metric_protocol_ref": "metric-protocol:classification-v1",
            "metric_protocol_version": "1.0.0",
            "primary_metric_ref": "metric:accuracy",
            "metrics": {"accuracy": 0.75, "macro_f1": 0.7},
        },
        producer="test.model_promotion",
    )
    final_errors = artifacts.write_json(
        "evaluations/runs/test/errors.json",
        {
            "format": "screph.image-final-evaluation-errors.v1",
            "evaluation_id": "evaluation:test",
            "purpose": "final_test",
            "errors": [{"sample_id": "sample:test"}],
        },
        producer="test.model_promotion",
    )
    final_result = artifacts.write_json(
        "evaluations/runs/test/result.json",
        {
            "format": "screph.image-final-evaluation-result.v1",
            "evaluation_id": "evaluation:test",
            "state": "completed",
            "purpose": "final_test",
            "source_run_id": "run:test",
            "task_ref": "classification.single_label.v1",
            "candidate_manifest_ref": candidate.artifact_ref,
            "candidate_manifest_digest": candidate.content_sha256,
            "evaluation_spec_ref": evaluation_spec.artifact_ref,
            "evaluation_spec_digest": evaluation_spec.content_sha256,
            "dataset_version_ref": dataset_version.version_ref,
            "dataset_version_digest": dataset_version.version_digest,
            "test_view_ref": test_view.artifact_ref,
            "test_view_digest": test_view.content_sha256,
            "test_sample_count": 4,
            "metric_protocol_ref": "metric-protocol:classification-v1",
            "metric_protocol_version": "1.0.0",
            "primary_metric_ref": "metric:accuracy",
            "metrics_ref": final_metrics.artifact_ref,
            "metrics_digest": final_metrics.content_sha256,
            "error_index_ref": final_errors.artifact_ref,
            "error_index_digest": final_errors.content_sha256,
            "exposure_ref": exposure.artifact_ref,
            "exposure_digest": exposure.content_sha256,
            "device": "cpu",
            "created_at": "2026-08-24T12:00:00Z",
        },
        producer="test.model_promotion",
    )
    finally_evaluated = promote_candidate(
        ModelPromotionRequest(
            artifact_root=str(artifact_root),
            candidate_manifest_ref=candidate.artifact_ref,
            candidate_manifest_digest=candidate.content_sha256,
            name="Cats and dogs · final",
            model_description="Recognizes whether a photograph contains a cat or a dog.",
            intended_use="Classify local cat and dog photographs.",
            confidence_threshold=0.6,
            note="Reviewed the locked-test EvaluationRun.",
            final_evaluation_result_ref=final_result.artifact_ref,
            final_evaluation_result_digest=final_result.content_sha256,
        )
    )
    final_card = json.loads(
        artifacts.resolve_ref(finally_evaluated.model_card_ref).read_text("utf-8")
    )
    evidence = json.loads(
        artifacts.resolve_ref(finally_evaluated.evaluation_evidence_ref).read_text(
            "utf-8"
        )
    )
    assert finally_evaluated.evaluation_status == "final_test_completed"
    assert final_card["evaluation_status"] == "final_test_completed"
    assert evidence["evaluation_id"] == "evaluation:test"
    assert evidence["test_sample_count"] == 4
    assert evidence["metrics"] == {"accuracy": 0.75, "macro_f1": 0.7}
    assert "errors" not in evidence

    selected = set_active_promoted_model(
        artifact_root,
        model_id=promoted.model_id,
        task_ref=promoted.task_ref,
    )
    assert selected == promoted
    assert load_promoted_model_catalog(
        artifact_root,
        task_ref="classification.single_label.v1",
    ).active_model_id == promoted.model_id

    destination = tmp_path / "exports"
    destination.mkdir()
    exported = export_promoted_model(
        finally_evaluated,
        artifact_root=artifact_root,
        destination_parent=destination,
    )
    bundle = Path(exported.directory)
    assert set(path.name for path in bundle.iterdir()) == set(exported.files)
    assert (bundle / "model.pt").read_bytes() == artifacts.resolve_ref(
        checkpoint.artifact_ref
    ).read_bytes()
    export_index = json.loads((bundle / "export.json").read_text("utf-8"))
    assert export_index["format"] == MODEL_EXPORT_FORMAT
    assert export_index["deployment_ref"] == "deployment.json"
    assert export_index["application_profile_ref"] == (
        "application-profile.json"
    )
    assert export_index["application_profile_digest"] == (
        finally_evaluated.application_profile_digest
    )
    assert json.loads((bundle / "evaluation-evidence.json").read_text("utf-8"))[
        "evaluation_status"
    ] == "final_test_completed"

    original_replace_json = ArtifactStore.replace_json

    def fail_active_pointer(self, artifact_ref, *args, **kwargs):
        if artifact_ref == "models/active-classification.json":
            raise OSError("injected active-pointer failure")
        return original_replace_json(self, artifact_ref, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(ArtifactStore, "replace_json", fail_active_pointer)
        published_not_active = promote_candidate(
            ModelPromotionRequest(
                artifact_root=str(artifact_root),
                candidate_manifest_ref=candidate.artifact_ref,
                candidate_manifest_digest=candidate.content_sha256,
                name="Published with deferred activation",
                model_description="Tests recoverable activation after publication.",
                intended_use="Exercise the two-step publication transaction.",
                confidence_threshold=0.6,
                note="Injected active-pointer failure.",
            )
        )

    assert published_not_active.is_active is False
    assert "injected active-pointer failure" in published_not_active.activation_error
    partial_catalog = load_promoted_model_catalog(
        artifact_root,
        task_ref="classification.single_label.v1",
    )
    assert partial_catalog.active_model_id == promoted.model_id
    assert published_not_active.model_id in {
        item.model_id for item in partial_catalog.models
    }

    recovered = set_active_promoted_model(
        artifact_root,
        model_id=published_not_active.model_id,
        task_ref=published_not_active.task_ref,
    )
    assert recovered.is_active is True
    assert recovered.activation_error == ""
    assert load_promoted_model_catalog(
        artifact_root,
        task_ref="classification.single_label.v1",
    ).active_model_id == published_not_active.model_id
