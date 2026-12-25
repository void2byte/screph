from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QWidget

from screen_selector.cv.task_catalog.builtin_parameters import COLOR_PARAMETERS
from screen_selector.cv.task_catalog.parameter_widget import RecipeParametersWidget
from screen_selector.cv.task_catalog.builtins import build_builtin_task_catalog
from screen_selector.cv.task_catalog.service import TaskCatalogService
from screen_selector.cv.task_catalog.parameters import (
    RecipeParameter,
    RecipeParameterBinding,
)


def test_shared_form_keeps_values_during_retranslation_and_resets_explicitly(qtbot):
    widget = RecipeParametersWidget()
    qtbot.addWidget(widget)
    widget.set_parameters(COLOR_PARAMETERS, {"cleanup_kernel": 5, "h_max": 80})
    widget.show()
    QApplication.sendEvent(widget, QEvent(QEvent.Type.LanguageChange))
    assert widget.values()["cleanup_kernel"] == 5
    assert widget.values()["h_max"] == 80
    widget.reset_button.click()
    assert widget.values()["cleanup_kernel"] == 0
    assert widget.values()["h_max"] == 180


def test_numeric_form_does_not_round_fine_values_or_large_integers(qtbot):
    widget = RecipeParametersWidget()
    qtbot.addWidget(widget)
    widget.set_parameters(
        (
            RecipeParameter(
                "fine",
                "Fine",
                "float",
                0.00001,
                (RecipeParameterBinding("step", "fine"),),
                0,
                1,
            ),
            RecipeParameter(
                "large",
                "Large",
                "int",
                10**15,
                (RecipeParameterBinding("step", "large"),),
            ),
        )
    )
    assert widget.values() == {"fine": 0.00001, "large": 10**15}


def test_catalog_opens_native_draft_with_common_settings(qtbot, monkeypatch):
    from screen_selector.cv.pipeline.ui.editor_widget import PipelineEditor
    from screen_selector.cv.app_mode import AppMode
    from screen_selector.cv.task_catalog import ui

    service = TaskCatalogService(build_builtin_task_catalog())
    monkeypatch.setattr(
        ui, "build_default_task_catalog_service", lambda **_kwargs: service
    )
    monkeypatch.setattr(PipelineEditor, "_load_initial", lambda self: None)
    monkeypatch.setattr(PipelineEditor, "_schedule_pipeline_save", lambda self: None)
    monkeypatch.setattr(ui, "set_current_algo_ui_mode", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        ui, "cv_app_mode_for_panel", lambda _panel, **_kwargs: AppMode.GENERAL
    )
    panel = QWidget()
    qtbot.addWidget(panel)
    editor = PipelineEditor(panel)
    panel.pipeline_editor = editor
    qtbot.addWidget(editor)
    widget = ui.CVTaskCatalogWidget(panel)
    qtbot.addWidget(widget)
    widget.task_box.setCurrentIndex(widget.task_box.findData("cv.segment_by_color"))
    widget.parameters_widget.set_values({"cleanup_kernel": 5})
    widget._create_draft()
    steps = {step.id: step for step in editor.get_spec().steps}
    assert steps["hsv_mask"].params["open_k"] == 5
    assert steps["morph"].params["close_k"] == 5
    widget.parameters_widget.reset_values()
    widget._restore_current_parameters()
    assert widget.parameters_widget.values()["cleanup_kernel"] == 5
    # Restore never discards a manual edit.
    draft = editor.get_spec()
    draft.steps[0].params["h_max"] = 77
    editor.import_spec(draft)
    widget._restore_current_parameters()
    assert editor.get_spec().steps[0].params["h_max"] == 77
    assert "изменена вручную" in widget.readiness_label.text()


def test_workspace_launcher_opens_graph_as_one_undoable_change(qtbot, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from screen_selector.cv.pipeline.method_graph_ui.workspace import (
        CVMethodFlowWorkspace,
    )
    from screen_selector.cv.pipeline.method_graph_ui.models import (
        graph_spec_semantic_digest,
    )
    from screen_selector.cv.task_catalog import ui
    from tests.test_cv_draft_relationship import _WorkspacePanel

    service = TaskCatalogService(build_builtin_task_catalog())
    monkeypatch.setattr(
        ui, "build_default_task_catalog_service", lambda **_kwargs: service
    )
    monkeypatch.setattr(ui, "set_current_algo_ui_mode", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes,
    )
    panel = _WorkspacePanel()
    qtbot.addWidget(panel)
    workspace = CVMethodFlowWorkspace(panel)
    qtbot.addWidget(workspace)
    panel.pipeline_editor = workspace
    before = graph_spec_semantic_digest(workspace.get_graph_spec())
    workspace.task_catalog_btn.click()
    dialog = workspace._task_catalog_dialog
    assert dialog.isVisible()
    widget = dialog.findChild(ui.CVTaskCatalogWidget)
    widget.task_box.setCurrentIndex(widget.task_box.findData("cv.extract_text"))
    widget.recipe_box.setCurrentIndex(
        widget.recipe_box.findData("cv.recipe.extract_text.ocr_cleanup_graph")
    )
    widget.parameters_widget.set_values({"gamma": 0.7})
    widget.create_button.click()
    assert not dialog.isVisible()
    assert service.parameters_for_draft(workspace.get_graph_spec())["gamma"] == 0.7
    workspace.graph_host._undo_history()
    assert graph_spec_semantic_digest(workspace.get_graph_spec()) == before
    workspace.close()
