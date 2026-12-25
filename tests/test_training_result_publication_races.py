"""Synthetic worker receipts remain bound to the exact immutable result bytes."""

import json
from dataclasses import replace

import pytest

from project_core import ArtifactStore, canonical_json_bytes, sha256_bytes
from tests.test_learning_training_supervisor import _publication_request
from training_experiments import result_publication as publication
from training_experiments.model_checkpoint_contract import checkpoint_format_for
from training_experiments.training_output_verification import (
    TRAINING_OUTPUT_VERIFICATION_FORMAT,
)


@pytest.fixture
def verified_outputs(tmp_path):
    request, work = _publication_request(tmp_path)
    checkpoint, metrics = work / "best-model.pt", work / "metrics.json"
    checkpoint.write_bytes(b"synthetic verified checkpoint; no model execution")
    metrics.write_bytes(canonical_json_bytes({
        "task_ref": request.task_ref, "backend_ref": request.backend_ref,
        "backend_version": "0.22.0+cpu", "epoch": 2,
        "training_sample_count": 2, "validation_sample_count": 2,
        "train_loss": 0.4, "validation_loss": 0.5, "accuracy": 0.75,
        "macro_f1": 0.7, "class_names": list(request.class_names), "errors": [],
    }))
    receipt = {
        "format": TRAINING_OUTPUT_VERIFICATION_FORMAT,
        "task_ref": request.task_ref, "backend_ref": request.backend_ref,
        "backend_version": "0.22.0+cpu", "architecture": request.architecture,
        "class_ids": list(request.class_ids), "class_names": list(request.class_names),
        "image_size": request.image_size,
        "experiment_spec_ref": request.experiment_spec_ref,
        "experiment_spec_digest": request.experiment_spec_digest,
        "checkpoint_file": checkpoint.name,
        "checkpoint_sha256": sha256_bytes(checkpoint.read_bytes()),
        "checkpoint_format": checkpoint_format_for(request.task_ref, request.backend_ref),
        "metrics_file": metrics.name, "metrics_sha256": sha256_bytes(metrics.read_bytes()),
        "training_sample_count": 2, "validation_sample_count": 2,
        "state_dict_key_count": 1,
        "state_dict_signature_sha256": sha256_bytes(b"synthetic state signature"),
        "verification": {"kind": "managed-worker-post-write-reload",
                         "weights_only": True, "state_dict_structure": "exact"},
    }
    (work / "output-verification.json").write_bytes(canonical_json_bytes(receipt))
    return request, work


@pytest.mark.parametrize("filename", ["best-model.pt", "metrics.json"])
def test_mutation_after_local_verification_cannot_publish_candidate_or_result(
    verified_outputs, monkeypatch, filename,
):
    request, work = verified_outputs
    validate = publication.load_training_output_verification

    def mutate(**kwargs):
        receipt = validate(**kwargs)
        (work / filename).write_bytes(b"changed after verification")
        return receipt

    monkeypatch.setattr(publication, "load_training_output_verification", mutate)
    with pytest.raises(RuntimeError, match="source digest"):
        publication.publish_training_result(request)
    artifacts = ArtifactStore(request.artifact_root)
    assert not artifacts.has_artifact("experiments/runs/test/candidate-model.json")
    assert not artifacts.has_artifact("experiments/runs/test/run-output.json")


def test_changed_frozen_dependency_is_rejected_before_candidate_publication(
    verified_outputs, monkeypatch,
):
    request, _ = verified_outputs
    write = ArtifactStore.write_file

    def change_published(self, artifact_ref, *args, **kwargs):
        record = write(self, artifact_ref, *args, **kwargs)
        if artifact_ref.endswith("/metrics.json"):
            target = self.resolve_ref(artifact_ref)
            changed = json.loads(target.read_bytes())
            changed["accuracy"] = 0.01
            target.write_bytes(canonical_json_bytes(changed))
        return record

    monkeypatch.setattr(ArtifactStore, "write_file", change_published)
    with pytest.raises(RuntimeError, match="Candidate metrics digest changed"):
        publication.publish_training_result(request)
    artifacts = ArtifactStore(request.artifact_root)
    assert not artifacts.has_artifact("experiments/runs/test/candidate-model.json")
    assert not artifacts.has_artifact("experiments/runs/test/run-output.json")


def test_successful_publication_uses_frozen_metrics_and_reloads_its_exact_receipt(
    verified_outputs, monkeypatch,
):
    request, work = verified_outputs
    expected = json.loads((work / "metrics.json").read_bytes())
    write = ArtifactStore.write_file

    def change_local_after_copy(self, artifact_ref, *args, **kwargs):
        record = write(self, artifact_ref, *args, **kwargs)
        if artifact_ref.endswith("/metrics.json"):
            (work / "metrics.json").write_bytes(b"local scratch is now unrelated")
        return record

    monkeypatch.setattr(ArtifactStore, "write_file", change_local_after_copy)
    published = publication.publish_training_result(request)
    loaded = publication.load_training_run_result(
        artifact_root=request.artifact_root,
        output_manifest_ref=published.output_manifest_ref,
        output_manifest_digest=published.output_manifest_digest,
    )
    assert dict(loaded.metrics) == expected


@pytest.mark.parametrize("mismatch", ["persisted_split", "request_dataset"])
def test_inconsistent_training_input_rejects_before_receipt_or_result_publication(
    verified_outputs, monkeypatch, tmp_path, mismatch,
):
    from tests.learning_training_fixtures import freeze_synthetic_dataset
    request, _ = verified_outputs
    artifacts = ArtifactStore(request.artifact_root)
    other, _ = freeze_synthetic_dataset(
        tmp_path, artifacts, token="different-input", task_ref=request.task_ref,
        samples_per_class=2,
    )
    if mismatch == "persisted_split":
        experiment = artifacts.load_json(request.experiment_spec_ref)
        experiment["training_data_view"].update(
            materialization_ref=other.training_view_ref, materialization_digest=other.training_view_digest,
            split_assignment_ref=other.split_ref, split_assignment_digest=other.split_digest,
        )
        record = artifacts.write_json("experiments/inconsistent.json", experiment, producer="test.binding")
        request = replace(request, experiment_spec_ref=record.artifact_ref,
                          experiment_spec_digest=record.content_sha256)
    else:
        request = replace(request, dataset_version_ref=other.version_ref,
                          dataset_version_digest=other.version_digest)
    monkeypatch.setattr(publication, "load_training_output_verification", lambda **_: pytest.fail(
        "Worker receipt was read before rejecting inconsistent frozen input"))
    with pytest.raises(RuntimeError, match="exact DatasetVersion|Publication DatasetVersion"):
        publication.publish_training_result(request)
    assert not artifacts.has_artifact("experiments/runs/test/candidate-model.json")
    assert not artifacts.has_artifact("experiments/runs/test/run-output.json")


def test_bound_synthetic_result_can_promote_without_changing_delivery_opt_in(verified_outputs):
    from training_experiments import ModelPromotionRequest, promote_candidate, load_promoted_model_catalog
    request, _ = verified_outputs
    published = publication.publish_training_result(request)
    result = publication.load_training_run_result(
        artifact_root=request.artifact_root, output_manifest_ref=published.output_manifest_ref,
        output_manifest_digest=published.output_manifest_digest,
    )
    promoted = promote_candidate(ModelPromotionRequest(
        artifact_root=request.artifact_root, candidate_manifest_ref=result.candidate_manifest_ref,
        candidate_manifest_digest=result.candidate_manifest_digest, name="Bound synthetic model",
        model_description="", intended_use="", confidence_threshold=.5, note="",
    ))
    assert promoted.is_active and not promoted.include_in_final_program
    catalog = load_promoted_model_catalog(request.artifact_root, task_ref=request.task_ref)
    assert catalog.active_model_id == promoted.model_id
    assert catalog.models == (promoted,)
