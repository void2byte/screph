"""Film consumes the ordinary result package and its exact saved CV sources."""
from hashlib import sha256
import json

import pytest

from tests.test_ros_save_strategy import ros_project, applied_cv_project
from ros_integration.save_strategy import prepare_saved_ros_output
from screen_selector.selector.persistence.result_project_adapter import (
    rebuild_result_project, declared_result_source_files,
)
from application_test_lab.ros_film.code_export import verify_saved_ros_package
from application_test_lab.ros_film.code_export import verify_selected_saved_run
from application_test_lab.ros_film.code_inspection import verified_source


def test_saved_run_selection_is_independent_of_later_editor_binding(applied_cv_project):
    from screen_selector.cv.code_export.project_subjects import capture_project_subjects
    from screen_selector.cv.result_store.execution_recipe import CVExecutionRecipeGraph

    project, code_subject = applied_cv_project
    document = json.loads(project.read_bytes())
    run = next(item for item in capture_project_subjects(document, project_dir=project.parent)
               if item.subject_id == code_subject)
    element = document["gui_elements"][0]
    # A later gallery calculation can become the current object binding while
    # the user explicitly exports an earlier saved result from its history.
    assert element["properties"]["cv_compute_binding"]["mode"] == "Pipeline"
    expected = dict(run_id=code_subject[4:], roi=run.source_binding["roi"],
                    recipe_sha256=CVExecutionRecipeGraph.from_dict(run.recipe).recipe_hash)
    kwargs = dict(subject_id=element["id"], subject_uuid=element["uuid_val"],
                  expected=expected, method="Edges")
    assert verify_selected_saved_run(document, project.parent, **kwargs) == expected["recipe_sha256"]
    with pytest.raises(AssertionError, match="selected saved recipe"):
        verify_selected_saved_run(document, project.parent, **{**kwargs, "expected": {
            **expected, "recipe_sha256": "0" * 64}})


def test_ordinary_save_receipt_reaches_exact_monaco_source_and_rejects_changed_default(ros_project):
    paths, subject_id, delivery = ros_project
    prepare_saved_ros_output(paths.source_project_path, default_subject_id=subject_id)
    rebuild_result_project(paths, source_files=declared_result_source_files(paths), language_code="ru_RU")
    document = json.loads(paths.source_project_path.read_bytes())
    element = document["gui_elements"][0]
    frozen = dict(saved_project_path=str(paths.source_project_path),
        result_project_descriptor=str(paths.result_root / "project.json"),
        project_sha256=delivery.index["canonical_sha256"], project_id=delivery.index["project_id"],
        subject_id=element["id"], subject_uuid=element["uuid_val"], saved_run_id=subject_id[4:])
    evidence = verify_saved_ros_package(paths.result_root, frozen)
    source = verified_source(evidence, paths.result_root.parent)
    assert source.subject_id == subject_id
    assert source.path == paths.result_root / evidence["verified_cv_selection"]["source_ref"]
    original = next(item for item in delivery.files
                    if item.target_ref.endswith("/pipeline.py"))
    assert source.source_sha256 == original.sha256
    assert evidence["owner"] == "Selector.Save.ROS2"
    manifest_path = paths.result_root / "src/screph_cv_node/screph_cv_node/package_manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    manifest["default_subject_id"] = "run:another-history-run"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    receipt_path = paths.result_root / "ROS_PACKAGE.json"
    receipt = json.loads(receipt_path.read_bytes())
    receipt["files"][manifest_path.relative_to(paths.result_root).as_posix()] = sha256(manifest_path.read_bytes()).hexdigest()
    receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
    with pytest.raises(AssertionError, match="exact saved film run"):
        verify_saved_ros_package(paths.result_root, frozen)


@pytest.mark.parametrize("exit_kind", ["operation_error", "generator_close"])
def test_save_preparation_is_already_inside_action_speech_scope(qapp, tmp_path, exit_kind):
    from types import SimpleNamespace
    from PySide6.QtCore import QObject
    from PySide6.QtWidgets import (
        QCheckBox, QComboBox, QDialog, QDialogButtonBox, QInputDialog, QPushButton, QWidget,
    )
    from application_test_lab.guided_tour.clock import ActiveClock
    from application_test_lab.ros_film.code_export import RosFilmProjectSave
    from application_test_lab.ros_film import save_menu

    selector, panel = QWidget(), QWidget()
    control = QCheckBox(panel)
    control.setObjectName("CVDeliveryCode")
    control.setChecked(True)
    settings = QDialog()
    settings.target_combo = QComboBox(settings)
    settings.open_code_tool_checkbox = QCheckBox(settings)
    settings.auto_start_code_agent_checkbox = QCheckBox(settings)
    settings.apply_button = QPushButton(settings)
    dialog = QInputDialog()
    dialog.setTextValue("name")
    dialog.show()
    dialog.hide()
    events = []
    ex = QObject()
    ex.parameters = {"narration_enabled": False}
    ex.clock = ActiveClock()
    ex.final_evidence = {}
    ex.cancel_requested = False
    ex.output = tmp_path
    ex.selector = selector
    selector.action_handler = SimpleNamespace()
    selector.tools_panel = SimpleNamespace(save_profile_change_btn=QPushButton(selector))
    ex.canvas = SimpleNamespace(data_manager=SimpleNamespace(
        cv_delivery_state=SimpleNamespace(profile=SimpleNamespace(mode="code"))))
    deferred = []
    ex.defer = deferred.append
    ex.set_host = lambda _: None
    ex.wait = lambda predicate, label, timeout: (label, predicate)
    def gesture(*args):
        yield from ()
    ex.presentation = SimpleNamespace(click=gesture, choose=gesture)
    owner = QObject()
    owner.ex, owner.nav = ex, SimpleNamespace(panel=panel)
    owner.actions, owner.presenting = ex.presentation, True
    owner.settings_dialog, owner.dialog = settings, dialog
    owner.subject_dialog, owner.error, owner.clicks = None, "", []
    owner.check = lambda: None
    def click(widget):
        if widget is settings.apply_button:
            settings.hide()
        if widget is dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok):
            # This is the actual film scheduler boundary, before any preparation wait.
            speech = ex.ros_action_speech
            assert not speech.closed and speech.row["scene"] == "06a"
            events.append("name_ok_scheduled_with_scope")
        result = SimpleNamespace(done=True)
        owner.clicks.append(result)
        return result
    owner._click = click
    root_click = SimpleNamespace(done=False)
    def save_only(_, *, actions=None):
        yield from ()
        return root_click
    original = save_menu.click_save_only
    save_menu.click_save_only = save_only
    flow = RosFilmProjectSave.run(owner)
    try:
        while True:
            label, predicate = next(flow)
            if label == "Подготовлен выбор сохранённой обработки ROS 2":
                break
            assert predicate()
        assert events == ["name_ok_scheduled_with_scope"]
        speech = ex.ros_action_speech
        assert not predicate() and not speech.closed
        if exit_kind == "operation_error":
            with pytest.raises(RuntimeError, match="Native preparation failed"):
                flow.throw(RuntimeError("Native preparation failed"))
        else:
            flow.close()
        assert speech.closed and not hasattr(ex, "ros_action_speech")
        assert len(deferred) == 1  # Safety net has not executed the cleanup.
    finally:
        flow.close()
        save_menu.click_save_only = original
        qapp.removeEventFilter(owner)
        for widget in (dialog, settings, panel, selector):
            widget.close()
