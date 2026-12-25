"""Small valid catalog metadata fixture. Checkpoint is bytes, NOT an inference model."""
from pathlib import Path
from project_core import ArtifactStore
from training_experiments.model_application import create_model_application_profile, suggested_model_application_values
from training_experiments.model_promotion import (PROMOTED_MODEL_FORMAT,
    PROMOTED_MODEL_REGISTRATION_FORMAT, MODEL_EVALUATION_EVIDENCE_FORMAT)


def create_catalog_fixture(root, *, token="a" * 32, name="Synthetic catalog A",
                           task_ref="classification.single_label.v1", active=True):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    artifacts = ArtifactStore(root)
    model_id = "model:" + token
    prefix = "models/promoted/" + token
    producer = "application_test_lab.catalog_fixture"
    status = "validation_only_prototype"
    checkpoint = artifacts.write_bytes(prefix + "/model.pt", b"synthetic catalog identity; no inference weights",
                                      file_ext="pt", producer=producer)
    evidence = artifacts.write_json(prefix + "/evaluation.json",
        {"format": MODEL_EVALUATION_EVIDENCE_FORMAT, "model_id": model_id, "evaluation_status": status}, producer=producer)
    card = artifacts.write_json(prefix + "/model-card.json", {
        "format": "screph.model-card.v1", "model_id": model_id, "task_ref": task_ref,
        "evaluation_status": status, "evaluation_evidence_ref": evidence.artifact_ref,
        "evaluation_evidence_digest": evidence.content_sha256, "confidence_threshold": 0.5}, producer=producer)
    manifest = artifacts.write_json(prefix + "/manifest.json", {
        "format": PROMOTED_MODEL_FORMAT, "model_id": model_id, "name": name, "task_ref": task_ref,
        "checkpoint_ref": checkpoint.artifact_ref, "checkpoint_digest": checkpoint.content_sha256,
        "model_card_ref": card.artifact_ref, "model_card_digest": card.content_sha256,
        "evaluation_status": status, "evaluation_evidence_ref": evidence.artifact_ref,
        "evaluation_evidence_digest": evidence.content_sha256}, producer=producer)
    profile = create_model_application_profile(artifact_root=root, model_id=model_id, task_ref=task_ref,
        model_manifest_ref=manifest.artifact_ref, model_manifest_digest=manifest.content_sha256,
        values=suggested_model_application_values(task_ref=task_ref, model_description="Synthetic Test Lab fixture; not trained"))
    artifacts.write_json(prefix + "/registration.json", {
        "format": PROMOTED_MODEL_REGISTRATION_FORMAT, "model_id": model_id, "task_ref": task_ref,
        "manifest_ref": manifest.artifact_ref, "manifest_digest": manifest.content_sha256,
        "application_profile_ref": profile.artifact_ref, "created_at": "2026-09-23T00:00:00Z"}, producer=producer)
    task_token = {"classification.single_label.v1": "classification",
                  "detection.axis_aligned_boxes.v1": "detection", "segmentation.instance_masks.v1": "segmentation"}[task_ref]
    if active:
        artifacts.write_json("models/active-" + task_token + ".json", {
            "format": "screph.active-image-model.v1", "model_id": model_id, "task_ref": task_ref,
            "manifest_ref": manifest.artifact_ref, "manifest_digest": manifest.content_sha256}, producer=producer)
    return model_id, checkpoint.artifact_ref, checkpoint.content_sha256
