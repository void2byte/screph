"""Shared view choice, ROI pinning and the real parameter editor lifecycle."""

from dataclasses import replace
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTranslator, Signal
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QListWidget, QVBoxLayout, QWidget
from shiboken6 import isValid

from screen_selector.cv.methods.core.params_editor import MethodParamsEditor
from screen_selector.cv.panel.constants import MODE_KEY_ROLE, UI_MODE_PIPELINE_GRAPH, UI_MODE_PIPELINE_LINEAR, UI_MODE_SINGLE_METHOD
from screen_selector.cv.panel.preview_selection import ProcessingPreviewSelection
from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec
from screen_selector.cv.pipeline.result_identity import ResultPublication
from screen_selector.cv.widgets.preview_selection_controls import PreviewSelectionControls
from screen_selector.cv.widgets.result_preview_label import ResultPreviewLabel
from screen_selector.shared.selection_context import SelectionContextToken


class LinearEditor(QWidget):
    changed = Signal()

    def __init__(self, panel):
        super().__init__(panel)
        self._panel = panel
        self._spec = PipelineSpec(steps=[StepSpec("a", "canny"), StepSpec("b", "canny")])
        self.authoring_scope = SimpleNamespace(generation=0, active=False)
        self._step_settings_windows = {}
        self.steps_list = QListWidget(self)
        for step in self._spec.steps:
            self.steps_list.addItem(step.id)
            self.steps_list.item(self.steps_list.count() - 1).setData(Qt.ItemDataRole.UserRole, step.id)
        self.steps_list.setCurrentRow(0)

    @property
    def committed_spec(self):
        return self._spec

    def get_spec(self):
        return self._spec

    def _get_selected_step(self):
        item = self.steps_list.currentItem()
        return self._get_step_by_id(item.data(Qt.ItemDataRole.UserRole)) if item else None

    def _get_step_by_id(self, identifier):
        return next((step for step in self._spec.steps if step.id == identifier), None)

    def _on_step_param_changed(self, identifier, name, value):
        self._get_step_by_id(identifier).params[name] = value
        self.changed.emit()


class GraphView(QWidget):
    selectionChanged = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.selected = "a"

    def get_selected_node_id(self):
        return self.selected

    def select_node(self, identifier):
        self.selected = identifier
        self.selectionChanged.emit(identifier)


class Panel(QWidget):
    result_ready = Signal(object)

    def __init__(self):
        super().__init__()
        self.context = SelectionContextToken(element_id="roi-1")
        self.values = {"cv.app_mode": "general", "general.simplified_mode": False}
        self.mw = SimpleNamespace(
            settings_manager=SimpleNamespace(
                get_setting=lambda key, default=None, **_kwargs: self.values.get(key, default),
                set_setting=lambda key, value: self.values.__setitem__(key, value) or True,
            ),
            canvas_controller=SimpleNamespace(_project_generation=1),
        )
        self._params_dirty = False
        self._method_params_by_mode = {}
        self.calls = []
        layout = QVBoxLayout(self)
        self.mode_box = QComboBox(self)
        for mode in (UI_MODE_SINGLE_METHOD, UI_MODE_PIPELINE_LINEAR, UI_MODE_PIPELINE_GRAPH):
            self.mode_box.addItem(mode)
            self.mode_box.setItemData(self.mode_box.count() - 1, mode, MODE_KEY_ROLE)
        self.single_method_box = QComboBox(self)
        self.single_method_box.addItem("Canny")
        self.single_method_box.setItemData(0, "Edges", MODE_KEY_ROLE)
        layout.addWidget(self.mode_box)
        layout.addWidget(self.single_method_box)
        self.preview = ResultPreviewLabel(self)
        self.preview.setMinimumHeight(120)
        self.method_params_editor = MethodParamsEditor(self, include_auto_tune=False)
        self.method_params_editor.set_mode("Edges")
        layout.addWidget(self.method_params_editor)
        self.pipeline_linear_editor = LinearEditor(self)
        self.pipeline_graph_editor = QWidget(self)
        self.pipeline_graph_editor.graph_view = GraphView(self.pipeline_graph_editor)
        self.pipeline_graph_editor.changed = self.pipeline_graph_editor.graph_view.selectionChanged
        self.pipeline_graph_editor.committed_spec = SimpleNamespace(nodes=[
            SimpleNamespace(id="a", title="First", node_type="canny"),
            SimpleNamespace(id="b", title="Second", node_type="canny"),
        ])
        self.auto_recalculate_result_chk = QCheckBox(self)
        self.selection = ProcessingPreviewSelection(self)
        self.controls = PreviewSelectionControls(self.selection, self)
        layout.addWidget(self.controls)
        layout.addWidget(self.preview)
        self.resize(520, 550)

    def current_selection_context_token(self):
        return self.context

    def apply(self, **kwargs):
        self.calls.append(kwargs)


def test_trial_preview_is_readonly_and_latest_navigation_wins(panel, qtbot, tmp_path):
    from screen_selector.cv.frame_trials.controller import FrameTrialsController
    from screen_selector.cv.frame_trials.store import FrameTrialStore
    from screen_selector.cv.utils.selection_context_guard import require_current_selection_context
    from PySide6.QtWidgets import QLabel

    publish(panel)
    panel.selection.select("final")
    ordinary_image = panel.last_preview_qimg.copy()
    ordinary_publication, ordinary_mask = panel._result_publication, panel.last_mask
    panel.preview_selection = panel.selection
    panel.pipeline_editor = SimpleNamespace(linear_editor=panel.pipeline_linear_editor)
    panel.pipeline_linear_editor.refresh_step_previews = lambda: None
    panel.pipeline_graph_editor._schedule_runtime_ui_refresh = lambda **kwargs: None
    panel.context_ports = SimpleNamespace(close_callbacks=[], jobs=SimpleNamespace(is_running=False))
    panel.automatic_compute = SimpleNamespace(invalidate=lambda: None)
    panel.metrics_label = QLabel(panel)
    store = FrameTrialStore(tmp_path)
    controller = panel.frame_trials = FrameTrialsController(panel, store=store)
    run_id = store.create_run({"indices": [0, 1]})
    store.write_frame(run_id, 0, image=image("red"))
    store.write_frame(run_id, 1, image=image("blue"))
    controller.run_id = run_id
    controller.manifest = store.finish_run(run_id, "completed")
    try:
        controller.show_frame(0)
        controller.show_frame(1)
        qtbot.waitUntil(lambda: color(panel) == "#0000ff", timeout=10000)
        assert panel.preview.result_display is None
        assert panel._result_publication == ordinary_publication
        assert panel.last_mask is ordinary_mask
        assert panel.last_preview_qimg == ordinary_image
        assert not require_current_selection_context(panel, operation="save_segments")
        assert controller.intercept_navigation(0)
        assert panel.selection.image is None
        assert "другому таймлайну" in panel.selection.empty_text
        controller.show_frame(0)
        controller.leave_preview()
        qtbot.waitUntil(lambda: not controller._preview_jobs.is_running, timeout=10000)
        assert panel.selection.image == ordinary_image
        assert panel.preview.result_display.publication == ordinary_publication
        assert panel.calls == []
        controller.clear_current()
        assert not controller.run_id
    finally:
        controller.close()


@pytest.fixture
def panel(qtbot):
    result = Panel()
    qtbot.addWidget(result)
    result.show()
    yield result
    result.selection.close()


def image(color, width=70, height=40):
    value = QImage(width, height, QImage.Format.Format_RGB32)
    value.fill(QColor(color))
    return value


def publish(panel, *, runtime="chain", trace=None, final=None):
    panel._pipeline_step_previews = trace if trace is not None else [
        {"id": "a", "type": "canny", "qimg": image("red")},
        {"id": "b", "type": "canny", "qimg": image("blue")},
    ]
    panel._result_publication_trace = panel._pipeline_step_previews
    panel._result_publication = ResultPublication("run-1", "cv_apply", "project", 1, "recipe", "context", runtime)
    panel.last_mask = panel._result_publication_mask = object()
    panel.last_roi = panel._result_publication_roi = object()
    panel.last_preview_qimg = final if final is not None else image("green", 1200, 850)
    panel.preview.setPixmap(QPixmap.fromImage(panel.last_preview_qimg))
    panel.result_ready.emit({})


def color(panel):
    return panel.selection.image.pixelColor(0, 0).name() if panel.selection.image is not None else None


def test_active_stage_follows_editing_selection_and_mode(panel):
    selection = panel.selection
    assert selection.active_stage() is None
    panel.mode_box.setCurrentIndex(panel.mode_box.findData(UI_MODE_PIPELINE_LINEAR, MODE_KEY_ROLE))
    first, second = selection.stages()
    assert selection.active_stage() == first
    selection.editing_stage(UI_MODE_PIPELINE_LINEAR, "b")
    assert selection.active_stage() == second
    panel.mode_box.setCurrentIndex(panel.mode_box.findData(UI_MODE_PIPELINE_GRAPH, MODE_KEY_ROLE))
    assert selection.active_stage() == ("a", "First")
    selection.editing_stage(UI_MODE_PIPELINE_GRAPH, "b")
    assert selection.active_stage() == ("b", "Second")
    selection.finish_editing_stage(UI_MODE_PIPELINE_GRAPH, "b")
    assert selection.active_stage() == ("a", "First")
    selection.editing_stage(UI_MODE_PIPELINE_GRAPH, "removed")
    assert selection.active_stage() == ("a", "First")
    panel.pipeline_graph_editor.graph_view.select_node("")
    assert selection.active_stage() is None
    panel.mode_box.setCurrentIndex(panel.mode_box.findData(UI_MODE_PIPELINE_LINEAR, MODE_KEY_ROLE))
    panel.pipeline_linear_editor.steps_list.setCurrentRow(-1)
    assert selection.active_stage() is None


def test_active_stage_reads_one_definition_in_current_language(panel, monkeypatch):
    from screen_selector.cv.methods.core import registry

    class Translator(QTranslator):
        def translate(self, context, text, disambiguation=None, n=-1):
            return "Translated edges" if context == "CVOperationNames" and text == "Edges (Canny)" else ""

    panel.mode_box.setCurrentIndex(panel.mode_box.findData(UI_MODE_PIPELINE_LINEAR, MODE_KEY_ROLE))
    panel.pipeline_linear_editor.steps_list.setCurrentRow(1)
    original = panel.selection.active_stage()
    lookup = registry.get_method_by_step_type
    calls = []

    def lookup_one(step_type, *, cv_mode):
        calls.append((step_type, cv_mode))
        return lookup(step_type, cv_mode=cv_mode)

    translator = Translator()
    QCoreApplication.installTranslator(translator)
    try:
        with monkeypatch.context() as patch:
            patch.setattr(panel.pipeline_linear_editor, "get_spec", lambda: pytest.fail("copied scheme"))
            patch.setattr(registry, "get_all_methods", lambda **kwargs: pytest.fail("read registry"))
            patch.setattr(registry, "get_method_by_step_type", lookup_one)
            assert panel.selection.active_stage() == ("b", "Translated edges")
            assert calls == [("canny", panel.pipeline_linear_editor.committed_spec.cv_mode)]
    finally:
        QCoreApplication.removeTranslator(translator)
    assert panel.selection.active_stage() == original


@pytest.mark.parametrize("mode,runtime", ((UI_MODE_PIPELINE_LINEAR, "chain"), (UI_MODE_PIPELINE_GRAPH, "graph")))
def test_default_follows_authoring_selection_and_unpinned_view_is_temporary(panel, mode, runtime):
    panel.mode_box.setCurrentIndex(panel.mode_box.findData(mode, MODE_KEY_ROLE))
    publish(panel, runtime=runtime)
    assert color(panel) == "#ff0000"
    panel.controls.combo.setCurrentIndex(panel.controls.combo.findData("final"))
    assert color(panel) == "#008000"
    if mode == UI_MODE_PIPELINE_LINEAR:
        panel.pipeline_linear_editor.steps_list.setCurrentRow(1)
    else:
        panel.pipeline_graph_editor.graph_view.select_node("b")
    assert panel.controls.combo.currentData() == "current"
    assert color(panel) == "#0000ff"
    assert panel.preview.result_display.stage_id == "b"


def test_pin_is_shared_and_restored_for_the_same_roi_only(panel, qtbot):
    panel.mode_box.setCurrentIndex(1)
    publish(panel)
    qtbot.mouseClick(panel.controls.pin, Qt.MouseButton.LeftButton)
    assert panel.selection.choice.target == "a" and panel.selection.choice.pinned
    second_controls = PreviewSelectionControls(panel.selection, panel)
    assert second_controls.pin.isChecked() and second_controls.combo.currentData() == "a"
    panel.pipeline_linear_editor.steps_list.setCurrentRow(1)
    assert color(panel) == "#ff0000"
    panel.context = replace(panel.context, element_id="roi-2")
    panel.selection.refresh()
    assert not panel.selection.choice.pinned and panel.selection.image is None
    publish(panel, final=image("yellow"))
    assert color(panel) == "#0000ff"
    panel.context = replace(panel.context, element_id="roi-1")
    panel.selection.refresh()
    assert panel.selection.choice.pinned and second_controls.combo.currentData() == "a"
    assert panel.selection.image is None
    publish(panel)
    assert color(panel) == "#ff0000"
    qtbot.mouseClick(panel.controls.pin, Qt.MouseButton.LeftButton)
    assert panel.controls.combo.currentData() == "current" and color(panel) == "#0000ff"


def test_final_can_be_pinned_and_updates_from_the_next_actual_run(panel):
    panel.mode_box.setCurrentIndex(1)
    publish(panel)
    panel.selection.select("final")
    panel.selection.pin(True)
    panel.pipeline_linear_editor.steps_list.setCurrentRow(1)
    assert color(panel) == "#008000"
    publish(panel, final=image("yellow"))
    assert color(panel) == "#ffff00" and panel.selection.choice.pinned
    panel.selection.select("current")
    assert panel.selection.choice.target == "b" and panel.selection.choice.pinned
    panel.pipeline_linear_editor.steps_list.setCurrentRow(0)
    assert color(panel) == "#0000ff"


def test_project_replacement_and_removed_step_cannot_borrow_old_pixels(panel):
    panel.mode_box.setCurrentIndex(1)
    publish(panel)
    panel.selection.pin(True)
    panel.pipeline_linear_editor._spec.steps.pop(0)
    panel.pipeline_linear_editor.changed.emit()
    assert panel.selection.image is None and panel.controls.pin.isEnabled()
    assert "недоступен" in panel.preview.text()
    panel.mw.canvas_controller._project_generation += 1
    panel.selection.refresh()
    assert not panel.selection.choice.pinned and panel.selection.image is None


def test_nonvisual_and_uncomputed_steps_do_not_substitute_input(panel):
    panel.mode_box.setCurrentIndex(1)
    assert panel.selection.image is None
    publish(panel, trace=[{"id": "a", "type": "canny",
                          "input_payloads": [{"port_key": "image", "kind": "image", "preview_qimg": image("red")}],
                          "output_payloads": [{"port_key": "values", "kind": "values", "available": True}]}])
    assert panel.selection.image is None
    assert "нет изображения" in panel.preview.text()
    panel.selection.select("b")
    assert panel.selection.image is None and "не рассчитано" in panel.preview.text()


def test_trace_replacement_cannot_borrow_another_execution_identity(panel):
    panel.mode_box.setCurrentIndex(1)
    publish(panel)
    panel._pipeline_step_previews = [{"id": "a", "qimg": image("yellow")}]
    panel.selection.refresh()
    assert panel.selection.image is None and panel.preview.result_display is None


def test_restored_view_keeps_full_final_bitmap_separate_from_displayed_step(panel, qtbot):
    panel.mode_box.setCurrentIndex(1)
    publish(panel)
    # History can restore the displayed step thumbnail, while the result owner
    # retains the full final frame. The view choice must not overwrite it.
    panel.preview.setPixmap(QPixmap.fromImage(image("red", 32, 20)))
    qtbot.waitUntil(lambda: panel.selection._final_image.size() == panel.last_preview_qimg.size())
    panel.selection.select("final")
    assert panel.selection.image == panel.last_preview_qimg
    panel.last_preview_qimg = None
    panel.preview.setPixmap(QPixmap.fromImage(image("red")))
    qtbot.waitUntil(lambda: panel.selection.image is None)
    assert "нет изображения" in panel.preview.text()


def test_fullscreen_uses_full_pixels_and_the_same_live_single_method_editor(panel, qtbot):
    publish(panel, runtime="method")
    editor = panel.method_params_editor
    parent, index = editor.parentWidget(), editor.parentWidget().layout().indexOf(editor)
    qtbot.mouseClick(editor.preview_button, Qt.MouseButton.LeftButton)
    popup = panel.preview._preview_popup
    qtbot.waitUntil(lambda: popup.isVisible())
    assert popup.isFullScreen()
    assert popup.settings_scroll.widget() is editor
    assert popup.viewer.image == panel.last_preview_qimg
    assert panel.preview.pixmap().width() <= 400 and panel.preview.pixmap().height() <= 180
    spin = editor.parameter_widget("threshold1")
    spin.setValue(73)
    qtbot.waitUntil(lambda: bool(panel.calls))
    assert panel.calls[-1] == {"force_save": False, "show_warning_dialogs": False, "automatic": True}
    assert editor.get_params()["threshold1"] == 73
    publish(panel, runtime="method", final=image("yellow", 1200, 850))
    assert popup.isVisible() and popup.viewer.image == panel.last_preview_qimg
    qtbot.mouseClick(popup.close_button, Qt.MouseButton.LeftButton)
    assert editor.parentWidget() is parent and parent.layout().indexOf(editor) == index


def test_fullscreen_pipeline_tunes_selected_step_while_showing_pinned_other_step(panel, qtbot):
    panel.mode_box.setCurrentIndex(1)
    publish(panel)
    panel.selection.pin(True)
    panel.pipeline_linear_editor.steps_list.setCurrentRow(1)
    popup = panel.preview.show_large_preview()
    assert popup.settings_dialog._step_id == "b"
    assert popup.viewer.image.pixelColor(0, 0) == QColor("red")
    control = popup.settings_dialog._widgets["threshold1"]
    control.primary_widget().setValue(83)
    qtbot.waitUntil(lambda: bool(panel.calls))
    assert panel.pipeline_linear_editor._get_step_by_id("b").params["threshold1"] == 83
    assert panel.pipeline_linear_editor._get_step_by_id("a").params == {}
    assert panel.method_params_editor.get_params()["threshold1"] != 83
    # The original scope guard still rejects a control from an old variant.
    panel.pipeline_linear_editor.authoring_scope.generation += 1
    control.primary_widget().setValue(93)
    qtbot.waitUntil(lambda: not isValid(popup) or not popup.isVisible())
    assert panel.pipeline_linear_editor._get_step_by_id("b").params["threshold1"] == 83
    assert not panel.pipeline_linear_editor._step_settings_windows


def test_roi_switch_closes_editor_and_cancels_local_pending_preview(panel, qtbot):
    publish(panel, runtime="method")
    popup = panel.preview.show_large_preview()
    editor = panel.method_params_editor
    editor.parameter_widget("threshold1").setValue(72)
    panel.context = replace(panel.context, element_id="roi-2")
    panel.selection.refresh()
    qtbot.wait(240)
    assert not isValid(popup) or not popup.isVisible()
    assert editor.parentWidget() is panel
    assert panel.calls == [] and panel.selection.image is None


def test_controls_retranslate_and_close_disconnects_from_shared_owner(panel, qtbot, monkeypatch):
    publish(panel, runtime="method")
    popup = panel.preview.show_large_preview()
    monkeypatch.setattr(PreviewSelectionControls, "tr", lambda _self, text: "translated:" + text)
    QApplication.sendEvent(popup.selection_controls, QEvent(QEvent.Type.LanguageChange))
    assert popup.selection_controls.combo.accessibleName().startswith("translated:")
    popup.close()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(popup)
    publish(panel, runtime="method", final=image("blue"))
    assert color(panel) == "#0000ff"


def test_graph_fullscreen_commits_through_authority_and_rejects_foreign_changes(panel, qtbot, monkeypatch):
    from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
    from screen_selector.cv.pipeline.method_graph_ui.host_widget import AdvancedCVMethodFlowHost

    host = AdvancedCVMethodFlowHost(panel, panel)
    panel.pipeline_graph_editor = host
    host.graph_view.selectionChanged.connect(panel.selection._selection_changed)
    host.changed.connect(panel.selection.refresh)
    host.mutate_graph_spec(lambda spec: spec.nodes.append(build_graph_node("canny", node_id="b")))
    host.graph_view.select_node("b")
    panel.mode_box.setCurrentIndex(2)
    with monkeypatch.context() as patch:
        patch.setattr(host, "get_graph_spec", lambda: pytest.fail("copied graph"))
        assert panel.selection.active_stage()[0] == "b"
    publish(panel, runtime="graph")
    dialog = host._create_node_settings_dialog("b")
    qtbot.addWidget(dialog)
    panel.preview.show_large_preview(settings_dialog=dialog)
    popup = panel.preview._preview_popup
    assert popup.settings_scroll.widget() is dialog.preview_settings
    control = dialog._param_widgets["threshold1"].primary_widget()
    control.setValue(81)
    qtbot.waitUntil(lambda: host._find_node_by_id("b").params["threshold1"] == 81)
    qtbot.waitUntil(lambda: bool(panel.calls))
    assert host._history.can_undo()
    warnings = []
    monkeypatch.setattr("ui_common.notifications.warning", lambda *_args: warnings.append(True))
    host.mutate_graph_spec(lambda spec: setattr(next(node for node in spec.nodes if node.id == "b"), "title", "Foreign change"))
    control.setValue(91)
    qtbot.waitUntil(lambda: bool(popup.status_label.text()))
    assert host._find_node_by_id("b").params["threshold1"] == 81
    assert host._find_node_by_id("b").title == "Foreign change"
    assert panel.selection.active_stage() == ("b", "Foreign change")
    assert warnings == []
    popup.close()
    assert dialog.preview_settings.parentWidget() is dialog


def test_presentation_chain_reuses_its_local_editor(panel, qtbot):
    from screen_selector.cv.panel.presentation_pipeline_editor import PresentationPipelineEditor
    from screen_selector.cv.panel.roles import CVPanelRole

    panel.panel_role = CVPanelRole.PRESENTATION_FULL_IMAGE
    panel.pipeline_editor = PresentationPipelineEditor(panel)
    panel.layout().addWidget(panel.pipeline_editor)
    panel.pipeline_editor.import_spec(PipelineSpec(steps=[StepSpec("a", "canny", params={"threshold1": 10})]))
    panel.pipeline_editor.steps_list.currentItemChanged.connect(panel.selection._selection_changed)
    panel.pipeline_editor.changed.connect(panel.selection.refresh)
    panel.mode_box.setCurrentIndex(1)
    publish(panel)
    popup = panel.preview.show_large_preview()
    assert popup.settings_scroll.widget() is panel.pipeline_editor.params_host
    panel.pipeline_editor._param_widgets["threshold1"].primary_widget().setValue(27)
    qtbot.waitUntil(lambda: bool(panel.calls))
    assert panel.pipeline_editor.get_spec().steps[0].params["threshold1"] == 27
    popup.close()
    assert panel.pipeline_editor.params_host.parentWidget() is panel.pipeline_editor


def test_presentation_editor_can_author_without_an_image_surface(panel, qtbot):
    from screen_selector.cv.panel.presentation_pipeline_editor import PresentationPipelineEditor

    del panel.preview
    editor = PresentationPipelineEditor(panel)
    qtbot.addWidget(editor)
    editor.import_spec(PipelineSpec(steps=[StepSpec("a", "canny")]))
    assert editor.preview_button is None
    assert editor.get_spec().steps[0].id == "a"


@pytest.mark.parametrize("mode,runtime", ((UI_MODE_PIPELINE_LINEAR, "linear"), (UI_MODE_PIPELINE_GRAPH, "graph")))
def test_variant_preview_uses_only_the_selected_variant_run(panel, qtbot, mode, runtime):
    from screen_selector.cv.methods.core.types import CVFrame
    from screen_selector.cv.variant_lab.contracts import CVVariantStudy
    from screen_selector.cv.variant_lab.execution import CVCaseRun

    panel.mode_box.setCurrentIndex(panel.mode_box.findData(mode, MODE_KEY_ROLE))
    publish(panel, runtime="chain" if runtime == "linear" else "graph")
    panel.mw.canvas_controller.data_manager = SimpleNamespace(current_project_id="project")
    lab = SimpleNamespace(study=CVVariantStudy(project_id="project"))
    run = CVCaseRun("case", "input", "case-digest", "input-digest", "completed",
                    compiled_digest="compiled", case_snapshot={"runtime_kind": runtime},
                    frame=CVFrame(preview_qimg=image("purple")),
                    trace=[{"id": "a", "type": "canny", "qimg": image("yellow")}])
    lab.run = run
    lab.selected_run = lambda: lab.run
    scope = panel.pipeline_linear_editor.authoring_scope
    scope.active, scope.lab = True, lab
    panel.pipeline_editor = SimpleNamespace(variant_scope=scope)
    panel.selection.refresh()
    assert color(panel) == "#ffff00"
    assert panel.preview.result_display.publication.run_id == run.run_id
    assert panel.preview.result_display.publication.run_kind == "variant_run"
    panel.selection.select("final")
    assert color(panel) == "#800080"
    lab.run = None
    qtbot.waitUntil(lambda: panel.selection.image is None)
    assert panel.preview.result_display is None
    assert "варианта" in panel.preview.text()
    # A run completion updates both surfaces without a main-ROI result signal.
    lab.run = run
    qtbot.waitUntil(lambda: color(panel) == "#800080")
    if runtime == "linear":
        popup = panel.preview.show_large_preview()
        popup.settings_dialog._widgets["threshold1"].primary_widget().setValue(80)
        qtbot.wait(240)
        assert panel.calls == []
        qtbot.mouseClick(popup.calculate_button, Qt.MouseButton.LeftButton)
        assert panel.calls[-1] == {"force_save": False, "show_warning_dialogs": False, "explicit_run": True}
        popup.close()
    scope.active = False
    panel.selection.refresh()
    assert color(panel) == "#008000"
