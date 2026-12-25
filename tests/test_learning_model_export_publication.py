"""Real portable export keeps its receipt after atomic directory publication."""

from pathlib import Path
import pytest

from project_core import ArtifactStore
from training_experiments import model_promotion as owner
from training_experiments.model_application import (
    create_model_application_profile, suggested_model_application_values,
)


@pytest.fixture
def promoted(tmp_path):
    artifacts = ArtifactStore(tmp_path / "artifacts")
    model_id, task = "model:" + "a" * 32, "classification.single_label.v1"
    checkpoint = artifacts.write_bytes("model.pt", b"opaque storage test checkpoint")
    metrics = artifacts.write_json("metrics.json", {
        "python_version": "3.12.10", "torch_version": "2.7.0+cpu", "backend_ref": "backend:torchvision",
        "backend_version": "0.22.0+cpu", "device": "cpu",
    })
    candidate = artifacts.write_json("candidate.json", {
        "format": owner.CANDIDATE_FORMAT, "task_ref": task,
        "checkpoint_ref": checkpoint.artifact_ref, "checkpoint_digest": checkpoint.content_sha256,
        "metrics_ref": metrics.artifact_ref, "metrics_digest": metrics.content_sha256,
        "recipe": {"image_size": 224}, "architecture": "mobilenet_v3_small",
        "backend_ref": "backend:torchvision", "class_ids": ["class:cat", "class:dog"],
        "class_names": ["Cat", "Dog"],
    })
    card = artifacts.write_json("card.json", {
        "format": "screph.model-card.v1", "model_id": model_id, "task_ref": task,
    })
    evidence = artifacts.write_json("evidence.json", {
        "format": owner.MODEL_EVALUATION_EVIDENCE_FORMAT, "model_id": model_id,
    })
    manifest = artifacts.write_json("manifest.json", {
        "format": owner.PROMOTED_MODEL_FORMAT, "model_id": model_id, "task_ref": task,
        "source_candidate_ref": candidate.artifact_ref, "source_candidate_digest": candidate.content_sha256,
        "checkpoint_ref": checkpoint.artifact_ref, "checkpoint_digest": checkpoint.content_sha256,
        "model_card_ref": card.artifact_ref, "model_card_digest": card.content_sha256,
        "evaluation_evidence_ref": evidence.artifact_ref, "evaluation_evidence_digest": evidence.content_sha256,
    })
    profile = create_model_application_profile(
        artifact_root=artifacts.root_dir, model_id=model_id, task_ref=task,
        model_manifest_ref=manifest.artifact_ref, model_manifest_digest=manifest.content_sha256,
        values=suggested_model_application_values(task_ref=task, model_description="Storage regression"),
    )
    model = owner.PromotedModel(
        model_id=model_id, name="Storage model", task_ref=task,
        manifest_ref=manifest.artifact_ref, manifest_digest=manifest.content_sha256,
        model_card_ref=card.artifact_ref, model_card_digest=card.content_sha256,
        checkpoint_ref=checkpoint.artifact_ref, checkpoint_digest=checkpoint.content_sha256,
        evaluation_status="validation_only_prototype", evaluation_evidence_ref=evidence.artifact_ref,
        evaluation_evidence_digest=evidence.content_sha256, confidence_threshold=.5,
        application_profile_ref=profile.artifact_ref, application_profile_digest=profile.artifact_digest,
        include_in_final_program=False,
    )
    destination = tmp_path / "exports"
    destination.mkdir()
    return artifacts, model, destination


@pytest.mark.parametrize("fault", ["postcommit_reads", "staging_cleanup"])
def test_export_receipt_survives_postcommit_observation_and_cleanup(promoted, monkeypatch, fault, caplog):
    artifacts, model, destination = promoted
    original_replace, original_resolve, original_iterdir = owner.os.replace, Path.resolve, Path.iterdir
    committed = []
    def replace(source, target):
        result = original_replace(source, target)
        if Path(target).parent == destination:
            committed.append(Path(target))
        return result
    monkeypatch.setattr(owner.os, "replace", replace)
    if fault == "postcommit_reads":
        def resolve(path, *args, **kw):
            if committed and path == committed[0]:
                raise OSError("postcommit observation failed")
            return original_resolve(path, *args, **kw)
        def iterdir(path):
            if committed and path == committed[0]:
                raise OSError("postcommit inventory failed")
            return original_iterdir(path)
        monkeypatch.setattr(Path, "resolve", resolve)
        monkeypatch.setattr(Path, "iterdir", iterdir)
    else:
        original_cleanup = owner.tempfile.TemporaryDirectory.cleanup
        def cleanup(staging):
            if Path(staging.name).name.startswith(".screph-model-export-") and committed:
                raise OSError("staging cleanup failed")
            return original_cleanup(staging)
        monkeypatch.setattr(owner.tempfile.TemporaryDirectory, "cleanup", cleanup)
    exported = owner.export_promoted_model(model, artifact_root=artifacts.root_dir,
                                          destination_parent=destination)
    assert Path(exported.directory) == committed[0]
    assert (Path(exported.directory) / "model.pt").read_bytes() == b"opaque storage test checkpoint"
    assert "export.json" in exported.files and "deployment.json" in exported.files
    if fault == "staging_cleanup":
        assert "staging cleanup failed" in caplog.text
