"""Real synthetic freezes; no model, training runtime or network is used."""

from dataclasses import replace
import builtins
import importlib
import json

import pytest

from learning_data import (
    ClassificationVersionRequest, DetectionVersionRequest, SegmentationVersionRequest,
    freeze_classification_version, freeze_detection_version, freeze_segmentation_version,
)
from learning_data.dataset_version import resolve_frozen_training_view
from project_core import ArtifactStore
from tests.test_learning_classification_version import _ready_draft as classification_draft
from tests.test_learning_detection_version import _ready_draft as detection_draft
from tests.test_learning_segmentation_version import _ready_draft as segmentation_draft
from training_experiments import VisionExperimentRequest, publish_vision_experiment
from training_experiments.training_inputs import TrainingInputError, load_verified_training_experiment

TASKS = (
    (classification_draft, ClassificationVersionRequest, freeze_classification_version,
     "classification.single_label.v1", "mobilenet_v3_small"),
    (detection_draft, DetectionVersionRequest, freeze_detection_version,
     "detection.axis_aligned_boxes.v1", "fasterrcnn_mobilenet_v3_large_320_fpn"),
    (segmentation_draft, SegmentationVersionRequest, freeze_segmentation_version,
     "segmentation.instance_masks.v1", "maskrcnn_resnet50_fpn"),
)


def _versions_and_request(tmp_path, case):
    draft, request_type, freeze, task, architecture = case
    store, artifacts = draft(tmp_path, samples_per_class=3)
    request = request_type(
        database_path=str(store.database_path), artifact_root=str(artifacts.root_dir),
        dataset_token="binding", expected_revision=store.revision,
        validation_fraction=.2, test_fraction=.1, seed=0,
    )
    store.close()
    first, second = freeze(request), freeze(replace(request, seed=3))
    base = tmp_path / "synthetic-base.pt"
    base.write_bytes(b"synthetic checkpoint; never loaded")
    experiment = VisionExperimentRequest(
        task_ref=task, artifact_root=str(artifacts.root_dir), run_token="binding", run_id="run:binding",
        dataset_version_ref=first.version_ref, dataset_version_digest=first.version_digest,
        training_view_ref=first.training_view_ref, training_view_digest=first.training_view_digest,
        split_ref=first.split_ref, split_digest=first.split_digest,
        architecture=architecture, pretrained=False, base_checkpoint_path=str(base),
        torch_version="synthetic", backend_ref="backend:torchvision", backend_version="synthetic",
        python_version="synthetic", resolved_device="cpu", upstream_weights_digest=None,
        upstream_weights_filename=None, epochs=2, batch_size=2, learning_rate=.001,
        image_size=64, seed=0, augmentation=False,
    )
    return artifacts, first, second, experiment


@pytest.mark.parametrize("case", TASKS, ids=["classification", "detection", "segmentation"])
def test_publication_uses_exact_manifest_owned_training_view_and_split(tmp_path, case):
    artifacts, first, _second, request = _versions_and_request(tmp_path, case)
    result = publish_vision_experiment(request)
    payload = artifacts.load_json(result.experiment_ref)
    assert payload["dataset_version_ref"] == first.version_ref
    assert payload["training_data_view"]["materialization_ref"] == first.training_view_ref
    assert payload["training_data_view"]["split_assignment_ref"] == first.split_ref
    assert load_verified_training_experiment(
        artifacts, result.experiment_ref, result.experiment_digest,
        expected_task_ref=request.task_ref,
    ) == payload


@pytest.mark.parametrize("case", TASKS, ids=["classification", "detection", "segmentation"])
@pytest.mark.parametrize("mixed", ["view", "split", "both"])
def test_independently_valid_other_version_inputs_reject_before_any_output(tmp_path, case, mixed):
    artifacts, _first, second, request = _versions_and_request(tmp_path, case)
    if mixed in {"view", "both"}:
        request = replace(request, training_view_ref=second.training_view_ref,
                          training_view_digest=second.training_view_digest)
    if mixed in {"split", "both"}:
        request = replace(request, split_ref=second.split_ref, split_digest=second.split_digest)
    with pytest.raises(RuntimeError, match="exact DatasetVersion"):
        publish_vision_experiment(request)
    assert not (artifacts.root_dir / "experiments").exists()


def test_mixed_version_would_train_on_the_claimed_versions_locked_test(tmp_path):
    artifacts, first, second, request = _versions_and_request(tmp_path, TASKS[0])
    def rows(ref):
        return [json.loads(line) for line in artifacts.read_bytes(ref).splitlines()]
    locked = {row["sample_id"] for row in rows(first.test_view_ref)}
    other_train = {row["sample_id"] for row in rows(second.training_view_ref) if row["split"] == "train"}
    assert locked & other_train
    with pytest.raises(RuntimeError, match="exact DatasetVersion"):
        publish_vision_experiment(replace(
            request, training_view_ref=second.training_view_ref,
            training_view_digest=second.training_view_digest,
            split_ref=second.split_ref, split_digest=second.split_digest,
        ))


def test_equal_bytes_at_another_ref_are_not_the_registered_materialization(tmp_path):
    artifacts, first, _, request = _versions_and_request(tmp_path, TASKS[0])
    alias = artifacts.write_bytes("datasets/alias-view.jsonl", artifacts.read_bytes(first.training_view_ref),
                                  producer="test.binding", file_ext="jsonl")
    assert alias.content_sha256 == first.training_view_digest
    with pytest.raises(RuntimeError, match="exact DatasetVersion"):
        publish_vision_experiment(replace(request, training_view_ref=alias.artifact_ref))
    assert not (artifacts.root_dir / "experiments").exists()


def test_manifest_bytes_are_bound_to_the_checked_digest_before_resolving(tmp_path, monkeypatch):
    artifacts, first, second, request = _versions_and_request(tmp_path, TASKS[0])
    read = ArtifactStore.read_bytes
    replaced = []
    def swap_before_read(self, ref, **kwargs):
        if ref == first.version_ref and not replaced:
            replaced.append(True)
            self.resolve_ref(ref).write_bytes(read(self, second.version_ref))
        return read(self, ref, **kwargs)
    monkeypatch.setattr(ArtifactStore, "read_bytes", swap_before_read)
    with pytest.raises(RuntimeError, match="DatasetVersion digest changed"):
        publish_vision_experiment(request)
    assert replaced and not (artifacts.root_dir / "experiments").exists()


@pytest.mark.parametrize("damage", ["missing_transform", "changed_split", "different_task"])
def test_resolver_rejects_incomplete_or_changed_frozen_identity(tmp_path, damage):
    artifacts, first, _, request = _versions_and_request(tmp_path, TASKS[0])
    manifest = artifacts.load_json(first.version_ref)
    if damage == "missing_transform":
        manifest["materialized_transforms"] = [item for item in manifest["materialized_transforms"]
                                               if item["artifact_ref"] != first.training_view_ref]
        record = artifacts.write_json("datasets/no-training-view.json", manifest, producer="test.binding")
        ref, digest = record.artifact_ref, record.content_sha256
    else:
        ref, digest = first.version_ref, first.version_digest
    if damage == "changed_split":
        artifacts.resolve_ref(first.split_ref).write_bytes(b"changed")
    task = "detection.axis_aligned_boxes.v1" if damage == "different_task" else request.task_ref
    with pytest.raises((RuntimeError, ValueError)):
        resolve_frozen_training_view(artifacts, ref, digest, expected_task_ref=task)


def _inconsistent_persisted_experiment(tmp_path, case):
    artifacts, first, second, request = _versions_and_request(tmp_path, case)
    published = publish_vision_experiment(request)
    payload = artifacts.load_json(published.experiment_ref)
    payload["training_data_view"].update(
        materialization_ref=second.training_view_ref, materialization_digest=second.training_view_digest,
        split_assignment_ref=second.split_ref, split_assignment_digest=second.split_digest,
    )
    inconsistent = artifacts.write_json("experiments/inconsistent.json", payload, producer="test.binding")
    return artifacts, request, inconsistent


@pytest.mark.parametrize("case", TASKS, ids=["classification", "detection", "segmentation"])
def test_existing_inconsistent_experiment_cannot_be_consumed(tmp_path, case):
    artifacts, request, inconsistent = _inconsistent_persisted_experiment(tmp_path, case)
    with pytest.raises(TrainingInputError, match="exact DatasetVersion"):
        load_verified_training_experiment(
            artifacts, inconsistent.artifact_ref, inconsistent.content_sha256,
            expected_task_ref=request.task_ref,
        )


WORKERS = (
    ("classification_worker", 0), ("detection_worker", 1), ("segmentation_worker", 2),
    ("ultralytics_detection_worker", 1), ("ultralytics_segmentation_worker", 2),
)


@pytest.mark.parametrize("worker,case_index", WORKERS)
@pytest.mark.parametrize("entrypoint", ["run_training", "run_preprocessing_preview"])
def test_real_worker_entry_rejects_existing_mismatch_before_ml_import_or_output(
    tmp_path, monkeypatch, worker, case_index, entrypoint,
):
    artifacts, _request, inconsistent = _inconsistent_persisted_experiment(tmp_path, TASKS[case_index])
    module = importlib.import_module("training_experiments." + worker)
    original_import = builtins.__import__
    def no_ml_import(name, *args, **kwargs):
        if name.split(".")[0] in {"torch", "torchvision", "ultralytics", "ray"}:
            raise AssertionError("ML runtime was imported before frozen input admission")
        return original_import(name, *args, **kwargs)
    monkeypatch.setattr(builtins, "__import__", no_ml_import)
    output = tmp_path / "must-not-be-created"
    with pytest.raises(RuntimeError, match="exact DatasetVersion"):
        getattr(module, entrypoint)({
            "artifact_root": str(artifacts.root_dir),
            "experiment_spec_ref": inconsistent.artifact_ref,
            "experiment_spec_digest": inconsistent.content_sha256,
            "output_dir": str(output),
        })
    assert not output.exists()


def test_distributed_worker_admits_frozen_input_before_importing_ray_or_torch(tmp_path, monkeypatch):
    from training_experiments import distributed_classification as worker
    artifacts, _request, inconsistent = _inconsistent_persisted_experiment(tmp_path, TASKS[0])
    spec_path = tmp_path / "worker-spec.json"
    spec_path.write_text("{}")
    monkeypatch.setattr(worker, "_read_spec", lambda _: {
        "artifact_root": str(artifacts.root_dir), "experiment_spec_ref": inconsistent.artifact_ref,
        "experiment_spec_digest": inconsistent.content_sha256, "resume_checkpoint_ref": None,
    })
    original_import = builtins.__import__
    def no_ml_import(name, *args, **kwargs):
        if name.split(".")[0] in {"torch", "torchvision", "ray"}:
            raise AssertionError("Distributed runtime imported before frozen input admission")
        return original_import(name, *args, **kwargs)
    monkeypatch.setattr(builtins, "__import__", no_ml_import)
    with pytest.raises(worker.ClassificationWorkerError, match="exact DatasetVersion"):
        worker.ray_classification_train_loop({"worker_spec_path": str(spec_path)})


def _candidate_for_experiment(artifacts, request, experiment_record):
    from training_experiments.model_checkpoint_contract import CANDIDATE_FORMAT
    experiment = artifacts.load_json(experiment_record.artifact_ref)
    return {
        "format": CANDIDATE_FORMAT, "run_id": request.run_id, "task_ref": request.task_ref,
        "architecture": request.architecture, "backend_ref": request.backend_ref,
        "experiment_spec_ref": experiment_record.artifact_ref,
        "experiment_spec_digest": experiment_record.content_sha256,
        "dataset_version_ref": request.dataset_version_ref,
        "dataset_version_digest": request.dataset_version_digest,
        "checkpoint_ref": experiment["base_model"]["artifact_ref"],
        "checkpoint_digest": experiment["base_model"]["content_sha256"],
        "execution": {"executor": "local", "world_size": 1, "batch_size_semantics": "per_worker",
                      "per_worker_batch_size": 2, "effective_global_batch_size": 2},
    }


@pytest.mark.parametrize("consumer", ["promotion", "final_evaluation"])
def test_inconsistent_persisted_training_cannot_gain_promotion_or_test_exposure(tmp_path, consumer):
    from training_experiments import (
        ModelPromotionRequest, promote_candidate, FinalEvaluationRequest, prepare_final_evaluation,
    )
    artifacts, request, inconsistent = _inconsistent_persisted_experiment(tmp_path, TASKS[0])
    candidate = artifacts.write_json(
        "experiments/candidate-for-inconsistent-input.json",
        _candidate_for_experiment(artifacts, request, inconsistent), producer="test.binding",
    )
    with pytest.raises(RuntimeError, match="exact DatasetVersion"):
        if consumer == "promotion":
            promote_candidate(ModelPromotionRequest(
                artifact_root=str(artifacts.root_dir), candidate_manifest_ref=candidate.artifact_ref,
                candidate_manifest_digest=candidate.content_sha256, name="Must not publish",
                model_description="", intended_use="", confidence_threshold=.5, note="",
            ))
        else:
            prepare_final_evaluation(FinalEvaluationRequest(
                artifact_root=str(artifacts.root_dir), source_run_id=request.run_id,
                candidate_manifest_ref=candidate.artifact_ref,
                candidate_manifest_digest=candidate.content_sha256, device="cpu",
            ))
    assert not (artifacts.root_dir / "models").exists()
    assert not (artifacts.root_dir / "evaluations").exists()


def test_candidate_cannot_relabel_its_training_as_another_valid_dataset_version(tmp_path):
    from training_experiments import ModelPromotionRequest, promote_candidate
    artifacts, _first, second, request = _versions_and_request(tmp_path, TASKS[0])
    experiment = publish_vision_experiment(request)
    record = artifacts.write_json(
        "experiments/valid-experiment-copy.json", artifacts.load_json(experiment.experiment_ref),
        producer="test.binding",
    )
    payload = _candidate_for_experiment(artifacts, request, record)
    payload.update(dataset_version_ref=second.version_ref, dataset_version_digest=second.version_digest)
    candidate = artifacts.write_json("experiments/wrong-candidate-dataset.json", payload, producer="test.binding")
    with pytest.raises(RuntimeError, match="ExperimentSpec does not match the candidate"):
        promote_candidate(ModelPromotionRequest(
            artifact_root=str(artifacts.root_dir), candidate_manifest_ref=candidate.artifact_ref,
            candidate_manifest_digest=candidate.content_sha256, name="Must not publish",
            model_description="", intended_use="", confidence_threshold=.5, note="",
        ))
    assert not (artifacts.root_dir / "models").exists()
