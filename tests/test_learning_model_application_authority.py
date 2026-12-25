"""Profile save authority is local to its project incarnation and artifact owner."""

from dataclasses import replace
import shutil
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QDialogButtonBox, QWidget

from learning_workspace.coordinator import LearningWorkspaceCoordinator
from learning_workspace.workflows import model_delivery as delivery
from project_core import ArtifactStore
from training_experiments.model_application import (
    create_model_application_profile, load_model_application_profile, suggested_model_application_values,
)
from training_experiments.model_promotion import PROMOTED_MODEL_FORMAT, PromotedModel


def _profile_owner(tmp_path, qtbot):
    root_a, root_b = tmp_path / "a", tmp_path / "b"
    artifacts = ArtifactStore(root_a)
    model_id, task = "model:" + "1" * 32, "classification.single_label.v1"
    manifest = artifacts.write_json(
        "models/promoted/" + "1" * 32 + "/manifest.json",
        {"format": PROMOTED_MODEL_FORMAT, "model_id": model_id, "task_ref": task},
        producer="test.profile-authority",
    )
    profile = create_model_application_profile(
        artifact_root=root_a, model_id=model_id, task_ref=task,
        model_manifest_ref=manifest.artifact_ref, model_manifest_digest=manifest.content_sha256,
        values=suggested_model_application_values(task_ref=task, model_description="origin A"),
    )
    shutil.copytree(root_a, root_b)
    other = ArtifactStore(root_b)
    model = PromotedModel(
        model_id=model_id, name="Shared imported model", task_ref=task,
        manifest_ref=manifest.artifact_ref, manifest_digest=manifest.content_sha256,
        model_card_ref="models/card.json", model_card_digest="sha256:" + "2" * 64,
        checkpoint_ref="models/model.pt", checkpoint_digest="sha256:" + "3" * 64,
        evaluation_status="validation_only_prototype", evaluation_evidence_ref="models/evidence.json",
        evaluation_evidence_digest="sha256:" + "4" * 64, confidence_threshold=.5,
        application_profile_ref=profile.artifact_ref, application_profile_digest=profile.artifact_digest,
        include_in_final_program=False,
    )
    binding = {"project": "project:A", "generation": 1, "scope": "project-A"}
    window = QWidget()
    qtbot.addWidget(window)
    window.temporal_project_context_provider = lambda: SimpleNamespace(
        project_ref=binding["project"], project_generation=binding["generation"])
    errors = []
    owner = SimpleNamespace(
        _main_window=window, _artifacts=artifacts, _scope_root=root_a, _scope_identity="project-A",
        _project_scope_identity=lambda: binding["scope"], _active=False,
        _model_application_dialogs={}, _model_application_authorities={},
        _connect_voice_input_requests=lambda _: None, _show_operation_failure=errors.append,
        _refresh_promoted_models=lambda **_: None,
        project_map_lineage_changed=SimpleNamespace(emit=lambda: None),
        _model_catalog_refresh=SimpleNamespace(invalidate=lambda: None),
        _close_inference_preview=lambda **_: None, _close_preprocessing_preview=lambda **_: None,
        _clear_segmentation_proposals=lambda: None, _handled_cv_handoff_runs=set(), _handoff_classes=set(),
        _dispose_training_controller=lambda: None, _clear_canvas_dataset_receipt_state=lambda: None,
        _close_store=lambda: None, _update_context_label=lambda: None,
        training_panel=SimpleNamespace(set_status_message=lambda _: None),
    )
    owner._save_model_application_profile = lambda dialog, model, values, origin: (
        delivery.save_model_application_profile(owner, dialog, model, values, origin))
    owner._forget_model_application_dialog = lambda model_id, dialog: (
        delivery.forget_model_application_dialog(owner, model_id, dialog))
    def ensure():
        owner._scope_identity = binding["scope"]
        owner._artifacts = other if binding["project"] == "project:B" else artifacts
        owner._scope_root = owner._artifacts.root_dir
    owner._ensure_project_scope = ensure
    return owner, model, profile, binding, artifacts, other, errors


@pytest.mark.parametrize("change", ["project", "generation", "artifact_owner", "ABA"])
def test_old_editor_cannot_opt_in_another_project_or_incarnation(tmp_path, qtbot, change):
    owner, model, profile, binding, a, b, errors = _profile_owner(tmp_path, qtbot)
    scopes = []
    owner.project_map_lineage_changed.emit = lambda: scopes.append(owner._scope_identity)
    delivery.request_model_application_profile(owner, model)
    dialog = owner._model_application_dialogs[model.model_id]
    authority = owner._model_application_authorities[model.model_id]
    dialog.agent_notes_edit.setPlainText("Keep this unsaved origin-A draft")
    edited = replace(profile.values, include_in_final_program=True,
                     input_source="A frames", output_usage="A output")
    try:
        if change in {"project", "ABA"}:
            binding.update(project="project:B", generation=2, scope="project-B")
            LearningWorkspaceCoordinator.sync_project_context(owner)
            assert scopes == ["project-B"]
            if change == "ABA":
                binding.update(project="project:A", generation=3, scope="project-A")
                LearningWorkspaceCoordinator.sync_project_context(owner)
                assert scopes == ["project-B", "project-A"]
        elif change == "generation":
            binding["generation"] = 2
            LearningWorkspaceCoordinator.sync_project_context(owner)
        else:
            owner._artifacts = ArtifactStore(a.root_dir)
        delivery.save_model_application_profile(owner, dialog, model, edited, authority)
        assert a.current_digest(profile.artifact_ref) == profile.artifact_digest
        assert b.current_digest(profile.artifact_ref) == profile.artifact_digest
        assert dialog.agent_notes_edit.toPlainText() == "Keep this unsaved origin-A draft"
        assert not dialog.buttons.button(QDialogButtonBox.StandardButton.Save).isEnabled()
        dialog.agent_notes_edit.setPlainText("Still cannot reactivate a revoked editor")
        assert not dialog.buttons.button(QDialogButtonBox.StandardButton.Save).isEnabled()
        delivery.request_model_application_profile(owner, model)
        fresh = owner._model_application_dialogs[model.model_id]
        assert fresh is not dialog
        delivery.forget_model_application_dialog(owner, model.model_id, dialog)
        assert owner._model_application_dialogs[model.model_id] is fresh
        fresh.force_close()
        assert not errors
    finally:
        dialog.force_close()


def test_current_editor_saves_only_to_its_captured_artifact_owner(tmp_path, qtbot):
    owner, model, profile, _binding, a, b, errors = _profile_owner(tmp_path, qtbot)
    delivery.request_model_application_profile(owner, model)
    dialog = owner._model_application_dialogs[model.model_id]
    dialog.include_checkbox.setChecked(True)
    dialog.input_source_edit.setPlainText("A frames")
    dialog.output_usage_edit.setPlainText("A output")
    dialog.buttons.button(QDialogButtonBox.StandardButton.Save).click()
    saved = load_model_application_profile(
        artifact_root=a.root_dir, model_id=model.model_id, task_ref=model.task_ref,
        model_manifest_ref=model.manifest_ref, model_manifest_digest=model.manifest_digest,
    )
    assert saved.values.include_in_final_program and saved.revision == 2
    assert b.current_digest(profile.artifact_ref) == profile.artifact_digest
    assert not errors
