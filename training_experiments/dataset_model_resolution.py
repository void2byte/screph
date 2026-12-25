"""Resolve a Canvas dataset intent against published primary models only."""

from pathlib import Path

from project_core import ArtifactReader
from training_experiments.model_promotion import load_promoted_model_catalog


def resolve_dataset_model(
    *, artifact_root: Path | None, dataset_id: str, task_ref: str
) -> dict:
    if artifact_root is None or not artifact_root.is_dir():
        return {"status": "awaiting_training"}
    artifacts = ArtifactReader(artifact_root)
    catalog = load_promoted_model_catalog(artifact_root, task_ref=task_ref)
    matching = []
    for model in catalog.models:
        if artifacts.current_digest(model.model_card_ref) != model.model_card_digest:
            raise ValueError("Dataset relation model card digest changed")
        card = artifacts.load_json(model.model_card_ref)
        version_ref = str(card["dataset_version_ref"])
        version_digest = str(card["dataset_version_digest"])
        if artifacts.current_digest(version_ref) != version_digest:
            raise ValueError("Dataset relation training version digest changed")
        version = artifacts.load_json(version_ref)
        if version["task_ref"] != task_ref:
            raise ValueError("Dataset relation training task mismatch")
        if version["dataset_id"] == dataset_id:
            matching.append((model, version_ref, version_digest))
    if not matching:
        return {"status": "awaiting_training"}
    active = next(
        (item for item in matching if item[0].model_id == catalog.active_model_id), None
    )
    if active is None:
        return {"status": "no_matching_active_model"}
    model, version_ref, version_digest = active
    return {
        "status": (
            "model_selected" if model.include_in_final_program else "model_not_enabled"
        ),
        "model_id": model.model_id,
        "model_manifest_ref": model.manifest_ref,
        "model_manifest_digest": model.manifest_digest,
        "dataset_version_ref": version_ref,
        "dataset_version_digest": version_digest,
    }
