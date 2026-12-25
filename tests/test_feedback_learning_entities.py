"""Owner-backed Learning selection and local actions without hover-time I/O."""

from dataclasses import replace
import json
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget, QVBoxLayout, QListWidget, QListWidgetItem, QComboBox, QTableWidget, QTableWidgetItem

from feedback.learning_entity_policy import learning_entity_identity, validate_learning_entity_metadata
from learning_workspace.context_feedback.entities import LearningEntityProvider
from learning_workspace.context_feedback.versions import PublishedDatasetVersion, read_published_versions
from test_feedback_authoring_providers import window_for, learning_workspace_for
from test_feedback_learning_entity_policy import properties


@pytest.fixture
def entity_surface(qtbot):
    panel = QWidget()
    layout = QVBoxLayout(panel)
    panel.object_list = QListWidget(panel)
    item = QListWidgetItem("PRIVATE label and geometry")
    item.setData(Qt.ItemDataRole.UserRole, "object:one")
    panel.object_list.addItem(item)
    panel._feedback_annotation_rows = {"object:one": properties("annotation")["data"]}
    panel._store = object()
    panel.dataset_version_combo = QComboBox(panel)
    panel.dataset_version_combo.addItem("Private description", PublishedDatasetVersion(**properties("dataset_version")["data"]))
    panel.run_history_table = QTableWidget(1, 1, panel)
    panel.run_history_table.setItem(0, 0, QTableWidgetItem("PRIVATE run text"))
    panel._run_history = (SimpleNamespace(**properties("training_run")["data"]),)
    panel.run_status_widget = QWidget(panel)
    panel.run_status_widget.setMinimumHeight(35)
    panel._feedback_current_run = dict(properties("training_run")["data"])
    for view in (panel.object_list, panel.dataset_version_combo, panel.run_history_table, panel.run_status_widget):
        layout.addWidget(view)
    window = window_for(qtbot, panel)
    learning_workspace_for(window, panel, detection_panel=panel, training_panel=panel)
    yield LearningEntityProvider(window), panel


@pytest.mark.parametrize("mode,kind", [("annotations", "annotation"), ("versions", "dataset_version"),
                                      ("runs", "training_run"), ("current", "training_run")])
def test_displayed_entities_capture_only_native_metadata_and_explicit_refresh(entity_surface, mode, kind):
    provider, panel = entity_surface
    key, _ = learning_entity_identity(properties(kind))
    candidate = provider._candidate(panel, mode, key, "surface")
    original = candidate.snapshot()
    validate_learning_entity_metadata(original.to_dict(), json.loads(original.properties_json))
    assert "PRIVATE" not in original.properties_json
    actions = provider.observation_actions(original)
    assert actions is not None
    actions.reveal()
    if mode == "annotations":
        panel._feedback_annotation_rows["object:one"] = {**panel._feedback_annotation_rows["object:one"], "draft_revision": 8}
    elif mode == "versions":
        panel.dataset_version_combo.setItemData(0, replace(panel.dataset_version_combo.currentData(), version_digest="sha256:" + "b" * 64))
    elif mode == "runs":
        panel._run_history = (SimpleNamespace(**{**properties(kind)["data"], "run_revision": 8}),)
    else:
        panel._feedback_current_run = {**panel._feedback_current_run, "run_revision": 8}
    with pytest.raises(ValueError, match="changed"):
        candidate.snapshot()
    refreshed = actions.refresh()
    assert refreshed.id != original.id and refreshed.target.key == original.target.key
    assert refreshed.target.revision != original.target.revision


@pytest.mark.parametrize("mutation", ["project", "generation", "store", "artifacts"])
def test_routes_reject_failed_project_load_and_rebound_owner(entity_surface, mutation):
    provider, panel = entity_surface
    key, _ = learning_entity_identity(properties("annotation"))
    original = provider._candidate(panel, "annotations", key, "surface").snapshot()
    actions = provider.observation_actions(original)
    window = provider._window()
    if mutation == "project":
        window.canvas_controller.data_manager.current_project_id = "unbound-new-project"
    elif mutation == "generation":
        window.canvas_controller._project_generation += 1
    elif mutation == "store":
        window.learning_workspace._store = object()
    else:
        window.learning_workspace._artifacts = object()
    with pytest.raises(ValueError):
        actions.refresh()
    with pytest.raises(ValueError):
        actions.reveal()


def test_catalog_without_draft_and_remote_run_without_revision(entity_surface):
    provider, panel = entity_surface
    panel._store = provider._window().learning_workspace._store = None
    key, _ = learning_entity_identity(properties("dataset_version"))
    assert provider._candidate(panel, "versions", key, "surface").snapshot().target.revision.startswith("sha256:")
    panel._run_history = (SimpleNamespace(**{**properties("training_run")["data"], "run_revision": None}),)
    provider.remember_focus(panel.run_history_table)
    panel.run_history_table.selectRow(0)
    assert provider.current_targets("surface") == ()


def test_real_classification_label_cache_never_reads_store_during_capture(qtbot, tmp_path, monkeypatch):
    from test_learning_classification_version import _ready_draft
    from learning_workspace.classification_panel import ClassificationDatasetPanel

    store, _artifacts = _ready_draft(tmp_path)
    panel = ClassificationDatasetPanel()
    panel.bind(store, None)  # No thumbnail pixels needed for metadata.
    window = window_for(qtbot, panel)
    learning_workspace_for(window, panel, classification_panel=panel)
    provider = LearningEntityProvider(window)
    data = panel.model._feedback_labels["sample:0"]
    last = panel.model._feedback_labels["sample:5"]
    last_key, _ = learning_entity_identity({"schema": "learning-entity-feedback.v1", "source": "selection", "entity_kind": "annotation", "data": last})
    sample_at = panel.model.sample_at
    inspected = []

    def counted_sample_at(index):
        inspected.append(index.row())
        return sample_at(index)

    monkeypatch.setattr(panel.model, "sample_at", counted_sample_at)
    assert provider._find(panel, "labels", last_key)[2] == last
    assert inspected == [panel.model.index_for_sample("sample:5").row()]
    monkeypatch.setattr(panel.model, "sample_at", sample_at)
    key, _ = learning_entity_identity({"schema": "learning-entity-feedback.v1", "source": "selection", "entity_kind": "annotation", "data": data})
    monkeypatch.setattr(store, "_draft_row", lambda: pytest.fail("SQLite read during feedback capture"))
    monkeypatch.setattr(store, "get_sample", lambda *_: pytest.fail("Sample read during feedback capture"))
    original = provider._candidate(panel, "labels", key, "surface").snapshot()
    payload = json.loads(original.properties_json)
    assert payload["data"]["class_id"] == "class:cat"
    assert payload["data"]["annotation_id"] == "sample:0"
    assert payload["data"]["annotation_revision"] is None
    assert "Cat" not in original.properties_json and "image-" not in original.properties_json
    from learning_data.classification_store import BulkSampleStateChange, SampleStateDelta
    before = panel.model.sample_at(panel.model.index(0, 0)).state
    change = BulkSampleStateChange(data["draft_id"], data["draft_revision"], data["draft_revision"] + 1,
        (SampleStateDelta("sample:0", before, replace(before, label_id="class:dog")),))
    panel.model.apply_change(change)
    updated = provider.observation_actions(original)
    # Binding a persisted old display is deliberately unavailable after it changed.
    assert updated is None
    changed = provider._candidate(panel, "labels", key, "surface").snapshot()
    assert json.loads(changed.properties_json)["data"]["class_id"] == "class:dog"
    assert changed.target.revision != original.target.revision
    store.close()


@pytest.mark.parametrize("task", ["detection", "segmentation"])
def test_actual_annotation_list_refresh_caches_native_revision_for_read_only_capture(qtbot, task):
    from hashlib import sha256
    from learning_data.detection_store import DetectionObject, AnnotationSourceKind
    from learning_data.segmentation_store import SegmentationInstance, SegmentationSourceKind
    from learning_data.instance_mask import BinaryInstanceMask
    from visual_authoring import GeometryBounds
    from learning_workspace.detection_panel import DetectionDatasetPanel
    from learning_workspace.segmentation_panel import SegmentationDatasetPanel

    panel = QWidget()
    view = QListWidget(panel)
    QVBoxLayout(panel).addWidget(view)
    panel.object_list = panel.instance_list = view
    panel._canvas = SimpleNamespace(selected_object_id="", selected_instance_id="")
    panel._sync_object_selection = panel._sync_instance_selection = lambda *_: None
    panel._sync_history_buttons = lambda: None
    common = dict(sample_id="sample:one", class_id="class:one", ordinal=0,
                  source_ref=None, created_at="2026-09-26T12:00:00Z", updated_at="2026-09-26T12:00:00Z")
    if task == "detection":
        obj = DetectionObject(object_id="object:one", bounds=GeometryBounds(0, 0, 8, 6),
                              geometry_revision=7, source_kind=AnnotationSourceKind.HUMAN, **common)
    else:
        mask = BinaryInstanceMask.from_rows(((True, True), (True, False)))
        obj = SegmentationInstance(instance_id="instance:one", mask=mask,
            mask_sha256="sha256:" + sha256(mask.to_bytes()).hexdigest(), mask_revision=8,
            source_kind=SegmentationSourceKind.HUMAN, **common)
    store = SimpleNamespace(revision=12, summary=lambda: SimpleNamespace(draft_id="dataset:one", revision=12),
        list_classes=lambda: [SimpleNamespace(class_id="class:one", name="PRIVATE CLASS")],
        list_objects=lambda _: [obj], list_instances=lambda _: [obj])
    panel._store = store
    method = DetectionDatasetPanel._refresh_objects if task == "detection" else SegmentationDatasetPanel._refresh_instances
    method(panel, "sample:one")
    window = window_for(qtbot, panel)
    learning_workspace_for(window, panel, **{task + "_panel": panel})
    provider = LearningEntityProvider(window)
    store.summary = lambda: pytest.fail("Annotation feedback read SQLite")
    data = next(iter(panel._feedback_annotation_rows.values()))
    key, _ = learning_entity_identity({"schema": "learning-entity-feedback.v1", "source": "selection", "entity_kind": "annotation", "data": data})
    frozen = provider._candidate(panel, "annotations", key, "surface").snapshot()
    assert data["annotation_revision"] == (7 if task == "detection" else 8)
    assert data["annotation_id"] == ("object:one" if task == "detection" else "instance:one")
    assert "PRIVATE" not in frozen.properties_json


def test_published_versions_loaded_without_candidate_by_existing_catalog_reader(tmp_path):
    from test_learning_classification_version import _ready_draft
    from learning_data import ClassificationVersionRequest, freeze_classification_version
    from learning_workspace.model_catalog_refresh import CatalogRequest, CatalogContext, read_catalogs

    store, artifacts = _ready_draft(tmp_path)
    request = ClassificationVersionRequest(database_path=str(store.database_path), artifact_root=str(artifacts.root_dir),
        dataset_token="version-test", expected_revision=store.revision, validation_fraction=0.34, test_fraction=0.1, seed=42)
    store.close()
    frozen = freeze_classification_version(request)
    context = CatalogContext("project-1", "1", "project-1", str(artifacts.root_dir), "", "", "", 0)
    result = read_catalogs(CatalogRequest(1, context), lambda: None)
    assert not result.error and len(result.dataset_versions) == 1
    assert result.dataset_versions[0].version_id == frozen.version_id
    assert result.dataset_versions[0].version_digest == frozen.version_digest
    assert read_published_versions(str(artifacts.root_dir), lambda: None) == result.dataset_versions


def test_history_and_current_run_cache_keep_native_control_revisions(qtbot, tmp_path, monkeypatch):
    from test_learning_training_supervisor import _publication_request, _create_supervisor_spec
    from learning_workspace import training_controller as module

    request, work_dir = _publication_request(tmp_path)
    spec, _path, store = _create_supervisor_spec(request, work_dir)
    snapshot = store.snapshot()
    controller = module.ImageTrainingController(workspace_root=tmp_path)
    try:
        summary = controller.refresh_run_history()[0]
        assert (summary.run_revision, summary.attempt_id, summary.attempt_revision) == (
            snapshot.run_revision, snapshot.attempt_id, snapshot.attempt_revision)
        received = []
        controller.displayed_run_changed.connect(received.append)
        controller._run_control, controller._supervisor_spec = store, spec
        monkeypatch.setattr(module, "reconcile_expired_supervisor", lambda *_: SimpleNamespace(snapshot=snapshot, status="unchanged"))
        monkeypatch.setattr(store, "events_since", lambda *_: ())
        controller._poll_durable_run()
        assert received[0]["run_revision"] == snapshot.run_revision
        assert received[0]["attempt_revision"] == snapshot.attempt_revision
        assert "updated_at" not in received[0]
    finally:
        controller._run_control = None
        controller.shutdown()
