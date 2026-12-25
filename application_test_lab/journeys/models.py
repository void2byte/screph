"""Qualify prepared real model artifacts without training or touching their originals."""

from dataclasses import replace
import json
from pathlib import Path
import shutil

from .base import PrerequisiteUnavailable


def dataset_binding(ex):
    from training_experiments.dataset_model_resolution import resolve_dataset_model
    from training_experiments.model_promotion import load_promoted_model_catalog, set_active_promoted_model
    from training_experiments.model_application import load_model_application_profile, update_model_application_profile
    from project_core import ArtifactStore
    requested = ex.parameters["fixture"]
    if not requested:
        raise PrerequisiteUnavailable("Provide a prepared fixture inside this session workspace: fixture.json and artifacts/ (two published models of one dataset)")
    original = (ex.context.workspace_root / requested).resolve(strict=True)
    if not original.is_relative_to(ex.context.workspace_root.resolve()):
        raise ValueError("Model fixture must be inside the managed workspace")
    data = json.loads((original / "fixture.json").read_text(encoding="utf-8"))
    task, dataset = data["task_ref"], data["dataset_id"]
    artifact_root = ex.output / "artifacts"
    shutil.copytree(original / "artifacts", artifact_root)
    catalog = load_promoted_model_catalog(artifact_root, task_ref=task)
    models = [m for m in catalog.models if m.model_id in data["model_ids"]]
    if len(models) != 2 or len(data["model_ids"]) != 2:
        raise ValueError("The binding fixture must identify exactly two published models")
    resolve = lambda identity=dataset: resolve_dataset_model(artifact_root=artifact_root, dataset_id=identity, task_ref=task)
    ex.check("Dataset may exist before any model", "awaiting_training", resolve("dataset:untrained-live-probe")["status"],
             matches=resolve("dataset:untrained-live-probe")["status"] == "awaiting_training")
    subject = ex.scene.add("dataset", (40, 40, 170, 140))
    binding = ex.scene.frame(subject).properties["learning_dataset"]
    binding.update(dataset_id=dataset, task_ref=task, name="Binding lifetime probe")
    ex.scene.publish()
    ex.scene.click(100, 90)
    yield ex.settle()
    resolutions = []
    for model in models:
        set_active_promoted_model(artifact_root, model_id=model.model_id, task_ref=task)
        profile = load_model_application_profile(artifact_root=artifact_root, model_id=model.model_id, task_ref=task,
                    model_manifest_ref=model.manifest_ref, model_manifest_digest=model.manifest_digest)
        if profile is None:
            raise ValueError("Published model has no application profile")
        for enabled in (False, True):
            profile = update_model_application_profile(artifact_root=artifact_root, current=profile,
                values=replace(profile.values, include_in_final_program=enabled,
                               input_source="Canvas dataset relation", output_usage="Live binding qualification"))
            result = resolve()
            expected = "model_selected" if enabled else "model_not_enabled"
            ex.check("Active model follows explicit final-program opt-in", expected, result,
                     matches=result["status"] == expected and result["model_id"] == model.model_id)
            resolutions.append(result)
            yield ex.settle()
    binding["name"] = "Renamed display label"
    ex.scene.publish()
    ex.check("Display name does not replace durable dataset identity", models[-1].model_id, resolve(),
             matches=resolve()["model_id"] == models[-1].model_id)
    # Corrupt only the disposable copy. A failed integrity check must never select another model.
    artifacts = ArtifactStore(artifact_root)
    card = artifacts.root_dir / models[-1].model_card_ref
    original_bytes = card.read_bytes()
    try:
        card.write_bytes(b"{}")
        rejected = False
        try:
            resolve()
        except (ValueError, OSError):
            rejected = True
        ex.check("Corrupt model artifact fails closed", True, rejected, matches=rejected)
    finally:
        card.write_bytes(original_bytes)
    ex.final_evidence.update(resolutions=resolutions, fixture=str(original), training_performed=False)
