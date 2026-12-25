"""Frozen publication identity and historical run rows, without artifact reads."""

from dataclasses import dataclass, replace
import json
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QLabel, QTableWidget, QVBoxLayout, QWidget

from feedback.artifact_policy import artifact_identity
from learning_workspace.context_feedback.artifacts import LearningArtifactProvider
from screen_selector.cv.context_feedback.runs import CVRunProvider
from test_feedback_authoring_providers import checked, learning_workspace_for, window_for


DIGEST = "sha256:" + "a" * 64


def promoted_model():
    from training_experiments.model_promotion import PromotedModel

    return PromotedModel("model:fixture", "PRIVATE MODEL NAME", "private:task", "private/model.json", DIGEST,
                         "private/card.json", DIGEST, "private/weights.bin", DIGEST, "private status",
                         "private/evidence.json", DIGEST, .5, "private/profile.json", DIGEST, True)


def training_result():
    from training_experiments.result_publication import TrainingRunResult

    class Forbidden:
        def __iter__(self):
            pytest.fail("Metrics/execution must never be traversed")

    return TrainingRunResult("run:fixture", "private/spec.json", DIGEST, "private/data.json", DIGEST,
                              None, None, None, (), "private/checkpoint.bin", DIGEST,
                              "private/metrics.json", DIGEST, "private/candidate.json", DIGEST,
                              Forbidden(), Forbidden())


@pytest.fixture
def learning_surface(qtbot):
    panel = QWidget()
    panel.promoted_combo = QComboBox(panel)
    panel.candidate_label = QLabel("PRIVATE MODEL DESCRIPTION", panel)
    QVBoxLayout(panel).addWidget(panel.promoted_combo)
    panel.layout().addWidget(panel.candidate_label)
    panel.promoted_combo.addItem("Private model name", promoted_model())
    panel._candidate = training_result()
    panel._store = object()
    window = window_for(qtbot, panel)
    learning_workspace_for(window, panel, training_panel=panel)
    yield LearningArtifactProvider(window), panel


@pytest.mark.parametrize("mutation", ["failed_project_load", "artifacts", "store", "generation"])
def test_learning_publication_rejects_stale_scope_and_generation(learning_surface, mutation):
    provider, panel = learning_surface
    candidate = provider._candidate("model", "surface", "model_catalog")
    window = provider._window()
    if mutation == "failed_project_load":
        window.canvas_controller.data_manager.current_project_id = "new-project"
    elif mutation == "artifacts":
        window.learning_workspace._artifacts = object()
    elif mutation == "store":
        window.learning_workspace._store = object()
    else:
        window.canvas_controller._project_generation += 1
    with pytest.raises(ValueError, match="changed"):
        candidate.snapshot()
    if mutation != "generation":
        with pytest.raises(ValueError, match="scope has changed"):
            provider._candidate("training_result", "surface", "candidate")


def test_model_catalog_without_open_dataset_keeps_exact_artifact_binding(learning_surface):
    provider, panel = learning_surface
    # bind_store(None) rebinds the training panel to workspace artifacts, then
    # publishes its catalog; a draft is not required to observe a released model.
    workspace = provider._window().learning_workspace
    panel._store = workspace._store = None
    panel._artifacts = workspace._artifacts
    frozen, payload = checked(provider._candidate("model", "surface", "model_catalog"))
    assert frozen.target.project_id == "project-1"
    assert payload["data"]["model_id"] == "model:fixture"


def test_promoted_model_native_id_and_digest_are_exact_without_names_paths_or_weights(learning_surface):
    provider, panel = learning_surface
    candidate = provider.targets_at(panel.promoted_combo.mapToGlobal(panel.promoted_combo.rect().center()),
                                    "surface", panel.promoted_combo)[0]
    frozen, payload = checked(candidate)
    assert payload["data"] == {"model_id": "model:fixture", "manifest_digest": DIGEST, "checkpoint_digest": DIGEST}
    assert json.loads(frozen.target.key) == ["model", "model:fixture"]
    assert frozen.target.revision == DIGEST
    assert "private" not in frozen.properties_json.lower()
    panel.promoted_combo.setItemData(0, replace(panel.promoted_combo.currentData(), manifest_digest="sha256:" + "b" * 64))
    with pytest.raises(ValueError, match="changed"):
        candidate.snapshot()


def test_candidate_and_dataset_version_are_distinct_frozen_refs_from_same_publication(learning_surface):
    provider, panel = learning_surface
    candidates = provider.targets_at(panel.candidate_label.mapToGlobal(panel.candidate_label.rect().center()),
                                     "surface", panel.candidate_label)
    observed = [checked(candidate) for candidate in candidates]
    assert [payload["entity_kind"] for _, payload in observed] == ["training_result", "dataset_version"]
    assert json.loads(observed[1][0].target.key) == ["dataset_version", DIGEST]
    assert all("private" not in observation.properties_json.lower() for observation, _ in observed)
    panel._candidate = replace(panel._candidate, run_id="run:new")
    for candidate in candidates:
        with pytest.raises(ValueError, match="changed"):
            candidate.snapshot()
    provider.remember_focus(panel)
    with pytest.raises(ValueError, match="focused"):
        provider.current_targets("surface")


@pytest.fixture
def run_surface(qtbot):
    from screen_selector.cv.variant_lab.contracts import CVVariantStudy
    from screen_selector.cv.variant_lab.execution import CVCaseRun
    from screen_selector.cv.variant_lab.widget import VariantLabWidget

    lab = QWidget()
    lab.table = QTableWidget(0, 5, lab)
    QVBoxLayout(lab).addWidget(lab.table)
    lab.study = CVVariantStudy(project_id="project-1")
    first = CVCaseRun("case", "input", "a" * 64, "b" * 64, "completed", run_id="run_old", compiled_digest="c" * 64)
    second = replace(first, run_id="run_new")
    lab.runs = [first, second]
    lab.tr = lambda text: text
    # Exercise the actual owner's row publication, including its native itemData.
    VariantLabWidget._refresh_table(lab)
    window = window_for(qtbot, lab)
    window.cv_panel_widget = SimpleNamespace(pipeline_editor=SimpleNamespace(variant_lab=lab))
    yield CVRunProvider(window), lab, first, second, VariantLabWidget._refresh_table


def test_variant_history_captures_clicked_old_run_instead_of_latest_matching_run(run_surface):
    provider, lab, first, second, _ = run_surface
    index = lab.table.model().index(0, 3)
    point = lab.table.viewport().mapToGlobal(lab.table.visualRect(index).center())
    candidate = provider.targets_at(point, "surface", lab.table.viewport())[0]
    frozen, payload = checked(candidate)
    assert payload["run_id"] == first.run_id != second.run_id
    assert frozen.target.revision == "" and payload["revision_status"] == "unknown"
    lab.table.selectRow(1)
    provider.remember_focus(lab.table)
    assert checked(provider.current_targets("surface")[0])[1]["run_id"] == second.run_id
    assert checked(candidate)[1]["run_id"] == first.run_id


@pytest.mark.parametrize("mutation", ["row_rebuild", "study", "project", "digest", "state", "removed"])
def test_variant_run_revalidates_exact_row_study_state_and_fingerprints(run_surface, mutation):
    provider, lab, first, second, publish = run_surface
    candidate = provider._candidate(lab.table.model().index(0, 0), "surface", "variant_run")
    if mutation == "row_rebuild":
        lab.runs.reverse()
        publish(lab)
    elif mutation == "study":
        lab.study = replace(lab.study, study_id="other-study")
    elif mutation == "project":
        lab.study = replace(lab.study, project_id="other-project")
    elif mutation == "digest":
        first.input_digest = "d" * 64
    elif mutation == "state":
        first.state = "running"
    else:
        lab.runs.remove(first)
    with pytest.raises(ValueError):
        candidate.snapshot()


def test_variant_pending_or_uncompiled_run_is_explicitly_unavailable(run_surface):
    provider, lab, first, *_ = run_surface
    first.state = "queued"
    with pytest.raises(ValueError):
        provider._candidate(lab.table.model().index(0, 0), "surface", "variant_run")

    first.state, first.compiled_digest = "completed", ""
    with pytest.raises(ValueError):
        provider._candidate(lab.table.model().index(0, 0), "surface", "variant_run")


@pytest.mark.parametrize("state", ["failed", "cancelled"])
def test_owner_failed_job_row_preserves_exact_run_with_unknown_compiled_digest(run_surface, state):
    from runtime.qt_jobs import JobStatus
    from screen_selector.cv.variant_lab.widget import VariantLabWidget

    @dataclass
    class Case:
        case_id: str = "case"
        spec_digest: str = "a" * 64
        label: str = "PRIVATE CASE"

    provider, lab, first, _, publish = run_surface
    lab._current_job = (Case(), SimpleNamespace(input_id="input", sha256="b" * 64, label="PRIVATE INPUT"), first.run_id)
    lab.context_revision = lambda: "context"
    lab._refresh_table = lambda: publish(lab)
    lab._input_changed = lambda: None
    lab.status = QLabel(lab)
    result = SimpleNamespace(request=SimpleNamespace(context_revision="context"),
                             status=JobStatus.FAILED if state == "failed" else JobStatus.CANCELLED,
                             error=SimpleNamespace(message="PRIVATE ERROR"))
    VariantLabWidget._finished(lab, result)
    actual = lab.runs[-1]
    assert actual.compiled_digest == "" and actual.state == state
    observation, properties = checked(provider._candidate(lab.table.model().index(len(lab.runs) - 1, 0),
                                                          "surface", "variant_run"))
    assert properties["run_id"] == actual.run_id and properties["compiled_digest"] is None
    assert "private" not in observation.properties_json.lower()


@pytest.mark.parametrize("field,bad", [("model_id", "model:C:/private"), ("manifest_digest", "private/path"),
                                      ("checkpoint_digest", "sha256:" + "f" * 63)])
def test_artifact_identity_rejects_path_like_refs_and_forged_digests(field, bad):
    data = {"model_id": "model:safe", "manifest_digest": DIGEST, "checkpoint_digest": DIGEST}
    data[field] = bad
    with pytest.raises(ValueError):
        artifact_identity("learning", {"schema": "learning-artifact-feedback.v1", "source": "model_catalog",
                                        "entity_kind": "model", "data": data})
