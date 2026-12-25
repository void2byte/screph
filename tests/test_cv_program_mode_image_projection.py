from ui_common.combobox import combo_item_enabled
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QLabel, QWidget

from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.methods.core.params_editor import MethodParamsEditor
from screen_selector.cv.methods.core.registry import get_method_by_step_type
from screen_selector.cv.panel.gui_automation_workspace import _gui_automation_surface_enabled
from screen_selector.cv.panel.industrial_workspace import _industrial_surface_enabled
from screen_selector.cv.panel.uav_workspace import _uav_surface_enabled
from screen_selector.cv.task_catalog.builtins import build_builtin_task_catalog
from screen_selector.cv.task_catalog.service import TaskCatalogService
from screen_selector.cv.task_catalog.ui import CVTaskCatalogWidget


class _Settings:
    def __init__(self):
        self.mode = "general"
        self.values = {}

    def get_setting(self, key, default=None, expected_type=None):
        return self.mode if key == "cv.app_mode" else self.values.get(key, default)

    def set_setting(self, key, value):
        self.values[key] = value
        return True


def _panel(qtbot):
    panel = QWidget()
    qtbot.addWidget(panel)
    panel.mw = SimpleNamespace(settings_manager=_Settings())
    panel.pipeline_editor = SimpleNamespace(apply_graph_spec_transition=lambda *_: None)
    return panel


@pytest.mark.parametrize("mode", tuple(AppMode))
def test_registered_recipe_projection_compiles_in_each_declared_mode(mode):
    service = TaskCatalogService(build_builtin_task_catalog())
    for task in service.tasks():
        for recipe in service.recipes_for_task(task.task_id):
            if mode.value in task.cv_modes and mode.value in recipe.cv_modes:
                draft = service.create_native_draft(task.task_id, recipe_id=recipe.recipe_id, cv_mode=mode.value)
                compiled = service.compile_native_plan(task.task_id, recipe_id=recipe.recipe_id, cv_mode=mode.value)
                assert compiled.compatible, (task.task_id, recipe.recipe_id, mode, compiled.issues)
                assert getattr(draft.cv_mode, "value", draft.cv_mode) == mode.value
                assert service.parameters_for_draft(draft) == draft.metadata["task_catalog"]["parameter_values"]
            else:
                with pytest.raises(ValueError, match="not shared"):
                    service.create_native_draft(task.task_id, recipe_id=recipe.recipe_id, cv_mode=mode.value)


def test_open_catalog_switch_keeps_recipe_and_parameter_values(qtbot):
    panel = _panel(qtbot)
    widget = CVTaskCatalogWidget(panel, panel)
    widget.task_box.setCurrentIndex(widget.task_box.findData("cv.segment_by_color"))
    values = widget.parameters_widget.values()
    values["h_min"] = 31
    widget.parameters_widget.set_values(values)
    recipe_id = widget.recipe_box.currentData()
    panel.mw.settings_manager.mode = "industrial"
    widget.refresh_program_mode_context()
    assert widget.task_box.currentData() == "cv.segment_by_color"
    assert widget.recipe_box.currentData() == recipe_id
    assert widget.parameters_widget.values() == values
    assert widget.create_button.isEnabled()
    assert widget.task_box.findData("cv.map_ui_elements") == -1


def test_catalog_keeps_incompatible_ui_task_as_explicit_blocker(qtbot):
    panel = _panel(qtbot)
    widget = CVTaskCatalogWidget(panel, panel)
    widget.task_box.setCurrentIndex(widget.task_box.findData("cv.map_ui_elements"))
    panel.mw.settings_manager.mode = "uav"
    widget.refresh_program_mode_context()
    assert widget.task_box.currentData() == "cv.map_ui_elements"
    assert not widget.create_button.isEnabled()
    assert not combo_item_enabled(widget.task_box, widget.task_box.currentIndex())


def test_shared_operation_keeps_authored_parameters_on_mode_switch(qtbot):
    panel = _panel(qtbot)
    editor = MethodParamsEditor(panel, include_auto_tune=False)
    editor.set_mode("Edges")
    editor.update_params({"threshold1": 37})
    expected = editor.get_params()
    panel.mw.settings_manager.mode = "industrial"
    editor.set_mode("Edges")
    assert editor.get_params() == expected


def test_unavailable_operation_keeps_authored_form_until_return(qtbot):
    panel = _panel(qtbot)
    editor = MethodParamsEditor(panel, include_auto_tune=False)
    editor.set_mode("Depth")
    editor.update_params({"source": "file", "depth_path": "authored-depth.npy"})
    expected = editor.get_params()
    panel.mw.settings_manager.mode = "gui_automation"
    editor.set_mode("Depth")
    assert editor.get_params() == expected
    panel.mw.settings_manager.mode = "general"
    editor.set_mode("Depth")
    assert editor.get_params() == expected


@pytest.mark.parametrize("mode", tuple(AppMode))
def test_domain_workspace_wiring_projects_general_union(qtbot, mode):
    panel = _panel(qtbot)
    panel.mw.settings_manager.mode = mode.value
    for subject, predicate in (
        (AppMode.GUI_AUTOMATION, _gui_automation_surface_enabled),
        (AppMode.INDUSTRIAL, _industrial_surface_enabled),
        (AppMode.UAV, _uav_surface_enabled),
    ):
        assert predicate(panel) is (mode in {AppMode.GENERAL, subject})


def test_conflicting_domain_ids_keep_distinct_exact_implementations():
    for step in ("template_match", "connected_components"):
        assert get_method_by_step_type(step, cv_mode=AppMode.GENERAL) is not get_method_by_step_type(step, cv_mode=AppMode.INDUSTRIAL)
    assert get_method_by_step_type("emit_result", cv_mode=AppMode.GENERAL) is None
    assert get_method_by_step_type("emit_result", cv_mode=AppMode.INDUSTRIAL) is not get_method_by_step_type("emit_result", cv_mode=AppMode.UAV)


def test_unavailable_selected_operation_blocks_before_input_or_worker(qtbot, monkeypatch):
    from screen_selector.cv.panel import apply_handler

    panel = _panel(qtbot)
    panel.mw.settings_manager.mode = "gui_automation"
    panel.metrics_label = QLabel(panel)
    monkeypatch.setattr(apply_handler, "get_current_algo_mode_key", lambda _panel: "Depth")
    monkeypatch.setattr(apply_handler, "get_current_algo_ui_mode", lambda _panel: "single_method")
    apply_handler.execute_apply(panel, show_warning_dialogs=False)
    # No context/input ports are installed: entering the dispatch path would
    # raise rather than quietly launching a replacement method.
    assert "Depth" in panel.metrics_label.text()
    assert "недоступна" in panel.metrics_label.text()


def test_real_panel_retains_omniparser_across_modes_and_task_catalog_visits(qtbot):
    from copy import deepcopy
    from PySide6.QtCore import QCoreApplication, QEvent
    from screen_selector.selector.ui.cv_panel import CVPanel
    from screen_selector.cv.panel.constants import MODE_KEY_ROLE, METHOD_UNAVAILABLE_ROLE
    from screen_selector.cv.panel.method_catalog import refresh_single_method_catalog

    parent = QWidget()
    parent.settings_manager = _Settings()
    qtbot.addWidget(parent)
    panel = CVPanel(parent)
    qtbot.addWidget(panel)
    try:
        panel.mode_box.setCurrentIndex(panel.mode_box.findData("single_method", MODE_KEY_ROLE))
        panel.single_method_box.setCurrentIndex(panel.single_method_box.findData("OmniParser", MODE_KEY_ROLE))
        panel.method_params_editor.parameter_widget("confidence").setValue(0.47)
        expected = deepcopy(panel.method_params_editor.get_params())
        assert expected["confidence"] == 0.47
        for mode in ("general", "gui_automation", "industrial", "uav", "general"):
            parent.settings_manager.mode = mode
            refresh_single_method_catalog(panel)
            assert panel.single_method_box.currentData(MODE_KEY_ROLE) == "OmniParser"
            assert bool(panel.single_method_box.currentData(METHOD_UNAVAILABLE_ROLE)) == (mode in {"industrial", "uav"})
            assert panel.method_params_editor.get_params() == expected, (mode, "mode refresh")
            panel.method_params_editor.retranslate_ui()
            assert panel.method_params_editor.get_params() == expected, (mode, "retranslation")
            panel.mode_box.setCurrentIndex(panel.mode_box.findData("pipeline_linear", MODE_KEY_ROLE))
            panel.pipeline_editor.task_catalog_btn.click()
            dialog = panel.pipeline_editor._task_catalog_dialog
            assert dialog.findChild(CVTaskCatalogWidget) is not None
            dialog.reject()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            qtbot.waitUntil(lambda: panel.pipeline_editor._task_catalog_dialog is None)
            panel.mode_box.setCurrentIndex(panel.mode_box.findData("single_method", MODE_KEY_ROLE))
            assert panel.method_params_editor.get_params() == expected, (mode, "return from task catalog")
            if mode in {"industrial", "uav"}:
                assert f"{mode}:OmniParser" not in panel._method_params_by_mode
    finally:
        panel.shutdown()
