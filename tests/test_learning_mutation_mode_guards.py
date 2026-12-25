"""Real Learning writes fail closed after a failed ProgramMode rollback."""

from unittest.mock import Mock

import pytest
from PySide6.QtCore import QItemSelectionModel

from learning_data import (
    CLASSIFICATION_TASK_REF, DETECTION_TASK_REF, INSTANCE_SEGMENTATION_TASK_REF,
    NewDetectionObject, NewSegmentationInstance, BinaryInstanceMask,
    DetectionReviewState, SegmentationReviewState,
)
from learning_workspace.coordinator import LearningWorkspaceCoordinator
from learning_workspace.training_controller import ImageTrainingController
from learning_workspace.workflows.datasets import create_empty_dataset
from tests.test_learning_workspace_gui import _main_window, _image_sample
from tests.test_program_mode_projection import composed
from visual_authoring import GeometryBounds


@pytest.fixture
def learning(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(ImageTrainingController, "probe_environment", lambda *args, **kwargs: True)
    window = _main_window()
    qtbot.addWidget(window)
    workspace = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    workspace.activate(open_canvas_sample=False)
    errors = []
    monkeypatch.setattr(workspace, "_show_operation_failure", errors.append)
    settings, owner, service, _ = composed(monkeypatch)
    owner.learning_workspace = workspace
    window.program_mode_transition_service = service
    yield workspace, service, errors
    workspace.shutdown()


def bind_dataset(workspace, tmp_path, task):
    database, *_ = create_empty_dataset(workspace, name="Mode guard", task_ref=task, class_names=("Object", "Other"))
    workspace._open_dataset(database, open_canvas_sample=False)
    store = workspace.current_store
    sample = _image_sample(tmp_path, workspace._artifacts, index=1)
    store.add_samples((sample,), expected_revision=store.revision)
    if task == DETECTION_TASK_REF:
        store.add_object(NewDetectionObject("object:1", sample.sample_id, store.list_classes()[0].class_id, GeometryBounds.from_xywh(1, 1, 4, 4)), expected_revision=store.revision)
    elif task == INSTANCE_SEGMENTATION_TASK_REF:
        store.add_instance(NewSegmentationInstance("instance:1", sample.sample_id, store.list_classes()[0].class_id, BinaryInstanceMask.from_rows([[1 <= x < 5 and 1 <= y < 4 for x in range(12)] for y in range(8)])), expected_revision=store.revision)
    workspace.dataset_panel.refresh_after_import()
    workspace._open_sample(sample.sample_id)
    return store, sample.sample_id


def break_projection(monkeypatch, service):
    monkeypatch.setattr("screen_selector.selector.application.program_mode_workspace_refresh.refresh_cv_mode_workspaces", lambda panel, *, context: ("broken.refresh",))
    result = service.transition("uav")
    assert result.status == "partial_failed"
    assert not result.rollback_result["ok"] and service.projection_error
    return result


@pytest.mark.parametrize("task", [DETECTION_TASK_REF, INSTANCE_SEGMENTATION_TASK_REF])
def test_actual_spatial_writes_and_history_block_then_recover(learning, tmp_path, monkeypatch, task):
    workspace, service, errors = learning
    store, sample_id = bind_dataset(workspace, tmp_path, task)
    canvas = workspace.detection_canvas if task == DETECTION_TASK_REF else workspace.segmentation_canvas
    panel = workspace.dataset_panel
    select = canvas.select_object if task == DETECTION_TASK_REF else canvas.select_instance
    item_id = "object:1" if task == DETECTION_TASK_REF else "instance:1"
    select(item_id)
    canvas.set_current_excluded(True)
    stack = canvas.undo_stack
    snapshot = (store.revision, store.get_sample(sample_id), tuple(store.list_classes()), stack.index(), stack.count())
    objects = tuple(store.list_objects(sample_id) if task == DETECTION_TASK_REF else store.list_instances(sample_id))
    break_projection(monkeypatch, service)
    assert not panel.add_class_button.isEnabled()
    assert not panel.empty_button.isEnabled()
    assert panel.sample_view.isEnabled() and panel.select_button.isEnabled()
    assert panel.export_annotations_button.isEnabled()
    prompt = Mock(return_value=("Forbidden", True))
    monkeypatch.setattr("learning_workspace.workflows.datasets.QInputDialog.getText", prompt)
    panel.add_class_button.click()
    workspace._add_class()
    prompt.assert_not_called()
    for command in (canvas.delete_selected, canvas.mark_current_empty,
                    lambda: canvas.update_selected(class_id=store.list_classes()[1].class_id),
                    lambda: canvas.set_current_excluded(False),
                    lambda: canvas.set_current_review_state(DetectionReviewState.APPROVED if task == DETECTION_TASK_REF else SegmentationReviewState.APPROVED)):
        with pytest.raises(ValueError, match="unavailable"):
            command()
    with pytest.raises(ValueError):
        create_empty_dataset(workspace, name="Forbidden", task_ref=task)
    stack.undo()
    stack.redo()
    stack.setIndex(0)
    panel._undo()
    panel._redo()
    select("")
    select(item_id)
    panel._sync_enabled_state()
    assert not panel.add_class_button.isEnabled()
    assert not panel.assign_selected_class_button.isEnabled()
    assert (store.revision, store.get_sample(sample_id), tuple(store.list_classes()), stack.index(), stack.count()) == snapshot
    assert tuple(store.list_objects(sample_id) if task == DETECTION_TASK_REF else store.list_instances(sample_id)) == objects
    monkeypatch.setattr("screen_selector.selector.application.program_mode_workspace_refresh.refresh_cv_mode_workspaces", lambda panel, *, context: ())
    assert service.transition("general").ok and not service.projection_error
    assert panel.add_class_button.isEnabled()
    stack.undo()
    assert not store.get_sample(sample_id).state.excluded
    canvas.set_current_excluded(True)
    assert store.revision > snapshot[0]


def test_classification_direct_slots_and_history_keep_data(learning, tmp_path, monkeypatch):
    workspace, service, errors = learning
    store, sample_id = bind_dataset(workspace, tmp_path, CLASSIFICATION_TASK_REF)
    panel = workspace.classification_panel
    index = panel.model.ensure_sample_loaded(sample_id)
    panel.sample_view.selectionModel().select(index, QItemSelectionModel.SelectionFlag.ClearAndSelect)
    panel._assign_class(store.list_classes()[0].class_id)
    snapshot = store.revision, store.get_sample(sample_id), panel.undo_stack.index()
    break_projection(monkeypatch, service)
    panel._assign_class(store.list_classes()[1].class_id)
    panel._set_excluded(True)
    panel.undo_stack.undo()
    panel.undo_stack.setIndex(0)
    assert (store.revision, store.get_sample(sample_id), panel.undo_stack.index()) == snapshot
    assert panel.sample_view.isEnabled()
    assert not panel.add_class_button.isEnabled()


@pytest.mark.parametrize("change", ["projection_failure", "successful_switch", "dataset_switch"])
def test_class_dialog_reentry_revalidates_original_destination(learning, tmp_path, monkeypatch, change):
    workspace, service, errors = learning
    store, _ = bind_dataset(workspace, tmp_path, DETECTION_TASK_REF)
    revision = store.revision
    def modal(*args, **kwargs):
        if change == "projection_failure":
            break_projection(monkeypatch, service)
        elif change == "successful_switch":
            assert service.transition("industrial").ok
        else:
            path, *_ = create_empty_dataset(workspace, name="Other", task_ref=DETECTION_TASK_REF, class_names=("Existing",))
            workspace._open_dataset(path, open_canvas_sample=False)
        return "Stale class", True
    monkeypatch.setattr("learning_workspace.workflows.datasets.QInputDialog.getText", modal)
    workspace._add_class()
    assert errors
    assert all(item.name != "Stale class" for item in workspace.current_store.list_classes())
    if change != "dataset_switch":
        assert store.revision == revision


@pytest.mark.parametrize("task", [DETECTION_TASK_REF, INSTANCE_SEGMENTATION_TASK_REF])
def test_annotation_import_rechecks_after_modal_confirmation(learning, tmp_path, monkeypatch, task):
    workspace, service, errors = learning
    store, _ = bind_dataset(workspace, tmp_path, task)
    before = store.revision
    from learning_workspace.workflows import annotation_io
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(annotation_io.QInputDialog, "getItem", lambda *args, **kwargs: ("COCO Detection (JSON)", True))
    monkeypatch.setattr(annotation_io.QFileDialog, "getOpenFileName", lambda *args, **kwargs: ("unused.json", ""))
    def confirm(*args, **kwargs):
        if not service.projection_error:
            break_projection(monkeypatch, service)
        return QMessageBox.StandardButton.Yes
    monkeypatch.setattr(annotation_io.QMessageBox, "question", confirm)
    importer = Mock()
    monkeypatch.setattr(annotation_io, "import_detection_coco" if task == DETECTION_TASK_REF else "import_segmentation_coco", importer)
    if task == DETECTION_TASK_REF:
        workspace._choose_detection_annotation_import()
    else:
        workspace._choose_segmentation_annotation_import()
    importer.assert_not_called()
    assert errors and store.revision == before


@pytest.mark.parametrize("recover", [False, True])
def test_media_dialog_and_late_materialization_cannot_write(learning, tmp_path, monkeypatch, recover):
    workspace, service, errors = learning
    store, _ = bind_dataset(workspace, tmp_path, DETECTION_TASK_REF)
    from learning_workspace.workflows import media_import
    from learning_workspace.folder_import import ImageImportPlan, MaterializedImageImport
    from learning_data import MediaSourceKind
    from runtime.qt_jobs import JobStatus
    from types import SimpleNamespace
    workspace._pending_import_context = workspace._dataset_mutation_context()
    workspace._pending_import_plan = ImageImportPlan(MediaSourceKind.FILE, "test", (), (), (), 0, ())
    sample = _image_sample(tmp_path, workspace._artifacts, index=2)
    before = store.revision, tuple(store.list_samples())
    started = Mock()
    monkeypatch.setattr(workspace._job_controller, "start", started)
    def files(*args, **kwargs):
        break_projection(monkeypatch, service)
        return ["unused.png"], ""
    monkeypatch.setattr(media_import.QFileDialog, "getOpenFileNames", files)
    workspace._choose_import_files()
    started.assert_not_called()
    if recover:
        monkeypatch.setattr("screen_selector.selector.application.program_mode_workspace_refresh.refresh_cv_mode_workspaces", lambda panel, *, context: ())
        assert service.transition("general").ok
    workspace._job_kind = "import-materialize"
    workspace._on_job_finished(SimpleNamespace(status=JobStatus.SUCCEEDED, value=MaterializedImageImport((sample,), 0)))
    assert (store.revision, tuple(store.list_samples())) == before
    assert errors
    if not recover:
        with pytest.raises(ValueError):
            workspace.dataset_assistant._require_available("annotation")


@pytest.mark.parametrize("task,target", [
    (CLASSIFICATION_TASK_REF, "uav"),
    (INSTANCE_SEGMENTATION_TASK_REF, "gui_automation"),
    (DETECTION_TASK_REF, "uav"),
])
def test_retained_draft_keeps_independent_new_dataset_admission(learning, tmp_path, monkeypatch, task, target):
    workspace, service, errors = learning
    store, sample_id = bind_dataset(workspace, tmp_path, task)
    panel = workspace.dataset_panel
    before = store.revision
    assert service.transition(target).ok
    assert workspace.current_store is store
    panel.sample_view.setCurrentIndex(panel.model.ensure_sample_loaded(sample_id))
    panel._sync_enabled_state()
    assert panel.new_dataset_button.isEnabled()
    assert workspace.new_dataset_action.isEnabled()
    if task == CLASSIFICATION_TASK_REF:
        assert not panel.add_class_button.isEnabled()
    break_projection(monkeypatch, service)
    panel._sync_enabled_state()
    assert not panel.new_dataset_button.isEnabled()
    assert not workspace.new_dataset_action.isEnabled()
    monkeypatch.setattr("screen_selector.selector.application.program_mode_workspace_refresh.refresh_cv_mode_workspaces", lambda panel, *, context: ())
    assert service.transition(target).ok
    panel._sync_enabled_state()
    assert panel.new_dataset_button.isEnabled()
    assert store.revision == before
    with monkeypatch.context() as patcher:
        patcher.setattr(workspace, "_training_data_locked", lambda: True)
        panel._sync_enabled_state()
        assert not panel.new_dataset_button.isEnabled()
    panel._sync_enabled_state()
    assert panel.new_dataset_button.isEnabled()
