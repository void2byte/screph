from types import SimpleNamespace
from contextlib import contextmanager
import csv
import json
import time

import cv2
import numpy as np
import pytest

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt, Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QGroupBox,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSplitter,
    QSpinBox,
    QDoubleSpinBox,
    QListWidget,
    QTabWidget,
    QTextEdit,
    QWidget,
)

from gui.agent_composition import configure_builtin_agent_ui
from screen_selector.cv.panel.panel_layout import (
    CV_DIAGNOSTICS_SECTION_MAX_HEIGHT,
    CV_DIAGNOSTICS_SECTION_MIN_HEIGHT,
    CV_DIAGNOSTICS_VIEW_MIN_HEIGHT,
    CV_PIPELINE_STAGE_MAX_HEIGHT,
    CV_PIPELINE_STAGE_MIN_HEIGHT,
    CV_PREVIEW_CANVAS_MIN_HEIGHT,
    CV_PREVIEW_SECTION_MAX_HEIGHT,
    CV_PREVIEW_SECTION_MIN_HEIGHT,
    CV_WORKSPACE_STAGE_MAX_HEIGHT,
    CV_WORKSPACE_STAGE_MIN_HEIGHT,
    configure_cv_panel_layout,
)
from screen_selector.cv.panel.industrial_workspace import (
    INDUSTRIAL_ACTION_BUTTON_MAX_WIDTH,
)
from screen_selector.cv.panel.mode_workspace_layout import (
    MODE_WORKSPACE_ACTION_MAX_WIDTH,
)
from screen_selector.cv.panel.ground_robotics_workspace import (
    GroundRoboticsCvWorkspace,
)
from screen_selector.cv.panel.point_prompt_controls import initialize_point_prompt_controls
from screen_selector.cv.panel.help import (
    HelpButton,
    get_algo_mode_tooltips,
    init_cv_tooltips,
    retranslate_help_buttons,
)
from screen_selector.cv.panel import overlay as cvp_overlay
from screen_selector.cv.panel.translation import retranslate_panel
from screen_selector.cv.panel.state import restore_ui_state
from screen_selector.cv.panel.resizable_stage import UserResizableStage
from screen_selector.cv.uav.domain.sources import UavInputBundle
from ui_common.scroll_area import install_scroll_area_content_guard


_APP = QApplication.instance() or QApplication([])
_LAYOUT_PANEL_OWNERS = []


@pytest.fixture(autouse=True)
def layout_panel_lifetime(qtbot):
    """Drain each layout test's owners before Qt destroys their widget tree."""
    from shiboken6 import isValid
    from runtime.qt_jobs import QtJobController
    start = len(_LAYOUT_PANEL_OWNERS)
    yield
    panels = _LAYOUT_PANEL_OWNERS[start:]
    del _LAYOUT_PANEL_OWNERS[start:]
    jobs = []
    for panel in panels:
        if isValid(panel):
            panel.shutdown()
            jobs.extend(panel.findChildren(QtJobController))
    qtbot.waitUntil(lambda: all(not isValid(job) or not job.is_running for job in jobs), timeout=5000)
    for panel in panels:
        if isValid(panel):
            panel.close()
            panel.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert all(not isValid(panel) for panel in panels)
    assert all(not isValid(job) for job in jobs)


class _DummyMethodParamsEditor(QWidget):
    step_type_changed = Signal(str)
    def __init__(self, *_args, **_kwargs):
        super().__init__()


class _DummyPipelineWorkspace(QWidget):
    def __init__(self, panel):
        super().__init__(panel)
        self.linear_group = QGroupBox("linear", self)
        self.graph_group = QGroupBox("graph", self)
        self.linear_editor = QWidget(self)
        self.graph_host = QWidget(self)
        self.linear_editor.steps_list = QListWidget(self.linear_editor)
        self.linear_editor.committed_spec = SimpleNamespace(steps=[])
        self.linear_editor.get_spec = lambda: self.linear_editor.committed_spec
        self.linear_editor._get_selected_step = lambda: None
        self.linear_editor.changed = _PanelStub(self.linear_editor).result_ready
        self.graph_host.graph_view = _PanelStub(self.graph_host)
        self.graph_host.graph_view.selectionChanged = self.graph_host.graph_view.result_ready
        self.graph_host.graph_view.get_selected_node_id = lambda: ""
        self.graph_host.committed_spec = SimpleNamespace(nodes=[])
        self.graph_host.get_graph_spec = lambda: self.graph_host.committed_spec
        self.graph_host.changed = _PanelStub(self.graph_host).result_ready


class _PanelStub(QWidget):
    result_ready = Signal(object)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.context_ports = SimpleNamespace(close_callbacks=[])
        self._closed = False

    def shutdown(self):
        if self._closed:
            return
        self._closed = True
        bridge = getattr(self, "ai_agent_cv_signal_bridge", None)
        if bridge is not None:
            bridge.disconnect()
        callbacks = tuple(self.context_ports.close_callbacks)
        self.context_ports.close_callbacks.clear()
        for callback in reversed(callbacks):
            callback()

    def closeEvent(self, event):
        self.shutdown()
        super().closeEvent(event)

    def current_selection_context_token(self):
        return SimpleNamespace(element_id="", presentation_id="")
    def tr(self, text: str) -> str:
        return text


class _CanonicalApplyCanvasStub:
    """Minimal Canvas contract for workspace-level canonical apply tests."""

    data_manager = SimpleNamespace(current_project_id="workspace_test_project")
    _project_generation = 1

    @contextmanager
    def canonical_markup_apply_transaction(self):
        yield

    def create_element(self, element, *, skip_signal: bool = False):
        del skip_signal
        self.add_element(element)
        return str(element.id)


class _BrokenTooltipWidget:
    def setToolTip(self, *_args, **_kwargs):
        raise RuntimeError("tooltip boom")


def _build_panel_stub():
    configure_builtin_agent_ui()
    panel = _PanelStub()
    _LAYOUT_PANEL_OWNERS.append(panel)
    panel.mw = SimpleNamespace(settings_manager=_SettingsStub())
    panel.capture_bar = None
    panel.mode_box = QComboBox(panel)
    panel.single_method_box = QComboBox(panel)
    panel.preset_box = QComboBox(panel)
    panel.save_segments_mode_box = QComboBox(panel)
    panel.session_id_edit = QLineEdit(panel)
    panel.session_id_edit.setText("cv_session")
    panel.apply_to_full_image_chk = QCheckBox(panel)
    panel.single_method_label = QLabel(panel)
    panel.lbl_preset = QLabel(panel)
    panel.point_prompt_auto_chk = QCheckBox(panel)
    panel.point_prompt_method_label = QLabel(panel)
    panel.point_prompt_method_box = QComboBox(panel)
    panel.point_prompt_enabled_chk = QCheckBox(panel)
    panel.point_prompt_scope_label = QLabel(panel)
    panel.point_prompt_scope_box = QComboBox(panel)
    panel.point_prompt_brush_label = QLabel(panel)
    panel.point_prompt_brush_radius_label = QLabel(panel)
    panel.point_prompt_start_correction_btn = QPushButton(panel)
    panel.point_prompt_correction_operation_box = QComboBox(panel)
    panel.point_prompt_correction_brush_radius = QSpinBox(panel)
    panel.point_prompt_correction_undo_btn = QPushButton(panel)
    panel.point_prompt_correction_redo_btn = QPushButton(panel)
    panel.point_prompt_cancel_correction_btn = QPushButton(panel)
    panel.point_prompt_remove_islands_threshold = QSpinBox(panel)
    panel.point_prompt_remove_islands_btn = QPushButton(panel)
    panel.point_prompt_fill_holes_btn = QPushButton(panel)
    panel.point_prompt_min_component_threshold = QSpinBox(panel)
    panel.point_prompt_min_component_btn = QPushButton(panel)
    panel.point_prompt_simplify_epsilon = QDoubleSpinBox(panel)
    panel.point_prompt_simplify_btn = QPushButton(panel)
    panel.point_prompt_vector_preview_btn = QPushButton(panel)
    panel.point_prompt_vector_components = QListWidget(panel)
    panel.point_prompt_publish_correction_btn = QPushButton(panel)
    panel.point_prompt_apply_selected_btn = QPushButton(panel)
    panel.lbl_segment_geometry = QLabel(panel)
    panel.segment_geometry_box = QComboBox(panel)
    panel.mode_description_label = QLabel(panel)
    panel.auto_tune_btn = QPushButton(panel)
    panel.delegate_algo_chk = QCheckBox(panel)
    panel.auto_tune_mode_combo = QComboBox(panel)
    panel.auto_tune_prompt_mode_btn = QPushButton(panel)
    panel.auto_tune_prompt_mic_btn = QPushButton(panel)
    panel.auto_apply_future_chk = QCheckBox(panel)
    panel.llm_settings_btn = QPushButton(panel)
    panel.auto_recalculate_result_chk = QCheckBox(panel)
    panel.apply_now_btn = QPushButton(panel)
    panel._history_toolbar = None
    panel._progress_widget = None
    panel.alpha_slider = QSlider(panel)
    panel.stroke_width = QSpinBox(panel)
    panel.lbl_alpha = QLabel(panel)
    panel.lbl_r = QLabel(panel)
    panel.lbl_g = QLabel(panel)
    panel.lbl_b = QLabel(panel)
    panel.color_r = QSpinBox(panel)
    panel.color_g = QSpinBox(panel)
    panel.color_b = QSpinBox(panel)
    panel.lbl_stroke = QLabel(panel)
    panel.show_overlay_chk = QCheckBox(panel)
    panel.fill_overlay_chk = QCheckBox(panel)
    panel.pick_color_btn = QPushButton(panel)
    panel.preview_outputs_bar = QWidget(panel)
    from screen_selector.cv.widgets.result_preview_label import ResultPreviewLabel
    panel.preview = ResultPreviewLabel(panel)
    panel.metrics_label = QLabel(panel)
    panel.llm_debug_text = QTextEdit(panel)
    panel.auto_tune_status_card = QFrame(panel)
    panel.apply_btn = panel.apply_now_btn
    panel.save_btn = QPushButton(panel)
    panel.save_to_results_btn = QPushButton(panel)
    panel.add_btn = QPushButton(panel)
    panel.reset_btn = QPushButton(panel)
    panel.clear_overlay_btn = QPushButton(panel)
    panel.pipette_btn = QPushButton(panel)
    panel.export_svg_btn = QPushButton(panel)
    panel.export_png_btn = QPushButton(panel)
    panel.export_mask_svg_btn = QPushButton(panel)
    panel.export_mask_png_btn = QPushButton(panel)
    panel.export_presets_btn = QPushButton(panel)
    panel.save_preset_btn = QPushButton(panel)
    panel.import_preset_btn = QPushButton(panel)
    panel.dH = QSpinBox(panel)
    panel.dS = QSpinBox(panel)
    panel.dV = QSpinBox(panel)
    panel.lbl_session = QLabel(panel)
    panel.recent_sessions_box = QComboBox(panel)
    panel.lbl_recent = QLabel(panel)
    panel.save_segments_btn = QPushButton(panel)
    panel.per_segment_color_chk = QCheckBox(panel)
    panel.edit_segment_colors_btn = QPushButton(panel)
    panel.add_mode_box = QComboBox(panel)
    return panel


def _configure_layout_panel(panel, *, expected_unavailable=False):
    """Compose with current owner authority and await the real deferred mount."""
    from screen_selector.program_mode import ProgramMode
    owner = panel.mw
    settings = owner.settings_manager
    if not hasattr(owner, "action_handler"):
        owner.action_handler = SimpleNamespace(
            main_window_ref=owner,
            _current_program_mode=lambda: ProgramMode(settings.get_setting("selector.app_mode", "general")),
        )
    if not hasattr(owner, "canvas_controller"):
        owner.canvas_controller = SimpleNamespace()
    if not hasattr(owner.canvas_controller, "data_manager"):
        owner.canvas_controller.data_manager = SimpleNamespace()
    manager = owner.canvas_controller.data_manager
    if not getattr(manager, "current_project_id", None):
        manager.current_project_id = "layout-fixture"
    configure_cv_panel_layout(panel)
    deadline = time.monotonic() + 10
    while not panel.extension_host.mounts and not panel.extension_host.error and time.monotonic() < deadline:
        _APP.processEvents()
    if expected_unavailable:
        assert panel.extension_host.error == "processing_context_unavailable"
        assert not panel.extension_host.mounts
    else:
        assert panel.extension_host.mounts, "Deferred mode contributions did not settle"
        assert not panel.extension_host.error, panel.extension_host.error


def test_algo_mode_descriptions_use_active_qt_translator(monkeypatch):
    monkeypatch.setattr(
        "screen_selector.cv.panel.help.QCoreApplication.translate",
        lambda context, source: f"translated:{context}:{source}",
    )

    tooltips = get_algo_mode_tooltips()

    assert tooltips["pipeline_linear"].startswith(
        "translated:CVPanelHelp:Pipeline: линейная последовательность"
    )
    assert tooltips["Visual-ReID"].startswith("translated:CVPanelHelp:Visual ReID:")


def _run_industrial_plan(panel, *, timeout_seconds: float = 10.0):
    workspace = panel.industrial_cv_workspace
    workspace.run_plan_from_panel()
    deadline = time.monotonic() + timeout_seconds
    while workspace._jobs.is_running and time.monotonic() < deadline:
        _APP.processEvents()
        time.sleep(0.001)
    _APP.processEvents()
    assert not workspace._jobs.is_running, "Industrial workspace job did not finish."
    return dict(getattr(panel, "industrial_cv_run", {}) or {})


def _load_latest_industrial_run(panel, *, timeout_seconds: float = 10.0):
    workspace = panel.industrial_cv_workspace
    succeeded = []
    workspace._jobs.succeeded.connect(
        lambda operation, _result: succeeded.append(operation)
    )
    workspace.load_latest_run_from_panel()
    deadline = time.monotonic() + timeout_seconds
    while workspace._jobs.is_running and time.monotonic() < deadline:
        _APP.processEvents()
        time.sleep(0.001)
    _APP.processEvents()
    assert not workspace._jobs.is_running, "Industrial workspace job did not finish."
    if "load_latest" not in succeeded:
        return {}
    return dict(getattr(panel, "industrial_cv_run", {}) or {})


def _configured_layout_panel(monkeypatch):
    monkeypatch.setattr("screen_selector.cv.methods.core.params_editor.MethodParamsEditor", _DummyMethodParamsEditor)
    monkeypatch.setattr("screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace", _DummyPipelineWorkspace)
    panel = _build_panel_stub()
    _configure_layout_panel(panel)
    panel.apply_now_btn.setText("Запустить и сохранить")
    panel.reset_btn.setText("Сбросить параметры")
    panel.save_to_results_btn.setText("Добавить маску в результаты")
    panel.add_btn.setText("Добавить как элементы")
    panel.single_method_label.setText("Операция")
    return panel


def test_configure_cv_panel_layout_uses_new_pipeline_blocks(monkeypatch, qtbot):
    from screen_selector.cv.panel.constants import MODE_KEY_ROLE, populate_algo_mode_box
    from screen_selector.cv.panel.mode import update_visible_groups_for_mode
    from screen_selector.cv.panel.help import get_algo_mode_tooltips

    panel = _configured_layout_panel(monkeypatch)
    panel._algo_mode_tooltips = get_algo_mode_tooltips()
    populate_algo_mode_box(panel, panel.mode_box)
    panel.single_method_box.addItem("Canny")
    panel.single_method_box.setItemData(0, "Edges", MODE_KEY_ROLE)
    scroll = QScrollArea()
    qtbot.addWidget(scroll)
    scroll.setWidgetResizable(True)
    scroll.setWidget(panel)
    install_scroll_area_content_guard(scroll, panel)
    panel.cv_columns_splitter.follow_viewport(scroll.viewport())
    scroll.resize(1280, 820)
    scroll.show()
    for mode in ("single_method", "pipeline_linear", "pipeline_graph", "no_processing", "single_method"):
        panel.mode_box.setCurrentIndex(panel.mode_box.findData(mode, MODE_KEY_ROLE))
        update_visible_groups_for_mode(panel)
        _APP.processEvents()
        is_pipeline = mode.startswith("pipeline_")
        assert panel.pipeline_stage.isVisible() == is_pipeline
        assert panel.pipeline_linear_group.isVisible() == (mode == "pipeline_linear")
        assert panel.pipeline_graph_group.isVisible() == (mode == "pipeline_graph")
        assert panel.method_params_group.isVisible() == (mode == "single_method")
        assert panel.single_method_box.isVisible()
        assert panel.mode_box.isHidden()
        assert panel.apply_now_btn.isVisible()
        if mode == "single_method":
            assert panel.mode_description_label.text() == panel._algo_mode_tooltips["Edges"]
    assert panel.method_params_group.isExpanded()
    for section in (panel.mode_tools_section, panel.diagnostics_section):
        assert section.isExpanded()
    assert panel.cv_left_column_widget.isAncestorOf(panel.mode_tools_section)
    assert panel.cv_right_column_widget.isAncestorOf(panel.diagnostics_section)
    assert panel.processing_agent_controls.bar.y() < panel.cv_overview_stage.y()
    assert panel.processing_agent_controls.dialog.isHidden()
    assert panel.apply_now_btn.mapTo(panel, QPoint()).y() < panel.single_method_box.mapTo(panel, QPoint()).y()
    assert panel.save_to_results_btn.mapTo(panel.cv_right_column_widget, QPoint()).y() >= panel.preview_stage.height()
    assert panel.general_image_cv_workspace is not None
    # General is the combined authoring surface of selectable contributions.
    assert panel.industrial_cv_workspace.isVisibleTo(panel)
    assert panel.uav_cv_workspace.isVisibleTo(panel)
    assert getattr(panel, "ground_robotics_cv_workspace", None) is None
    panel.close()


def test_cv_panel_short_viewport_scrolls_without_compressing_stages(monkeypatch):
    panel = _configured_layout_panel(monkeypatch)
    panel.pipeline_stage.hide()
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setWidget(panel)
    install_scroll_area_content_guard(scroll, panel)
    panel.cv_columns_splitter.follow_viewport(scroll.viewport())
    scroll.resize(1280, 360)
    scroll.show()
    for _ in range(6):
        _APP.processEvents()
    assert scroll.verticalScrollBar().maximum() > 0
    assert panel.preview.height() >= CV_PREVIEW_CANVAS_MIN_HEIGHT
    assert panel.apply_now_btn.visibleRegion().isEmpty() is False
    assert scroll.horizontalScrollBar().maximum() == 0

    scroll.resize(610, 360)
    for _ in range(6):
        _APP.processEvents()
    assert panel.cv_columns_splitter.orientation() == Qt.Orientation.Vertical
    for button in (panel.apply_now_btn, panel.reset_btn, panel.save_to_results_btn, panel.add_btn):
        assert button.width() >= button.minimumSizeHint().width()
        assert button.parentWidget().rect().contains(button.geometry())
    scroll.ensureWidgetVisible(panel.save_to_results_btn)
    _APP.processEvents()
    assert not panel.save_to_results_btn.visibleRegion().isEmpty()
    scroll.resize(1280, 360)
    for _ in range(6):
        _APP.processEvents()
    assert panel.cv_columns_splitter.orientation() == Qt.Orientation.Horizontal
    scroll.close()


def test_optional_sections_toggle_from_label_and_keyboard(qtbot):
    from screen_selector.cv.widgets import CollapsibleGroup
    section = CollapsibleGroup("Настройки наложения")
    section.setContent(QLabel("Настройки цвета"))
    qtbot.addWidget(section)
    section.show()
    button = section._toggle
    assert button.accessibleName() == "Настройки наложения"
    QTest.mouseClick(button, Qt.MouseButton.LeftButton, pos=QPoint(button.width() - 15, button.height() // 2))
    assert section.isExpanded()
    button.setFocus()
    QTest.keyClick(button, Qt.Key.Key_Space)
    assert not section.isExpanded()


def test_linear_pipeline_scrolls_internally_when_content_exceeds_stage(monkeypatch):
    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )
    panel = _build_panel_stub()
    _configure_layout_panel(panel)
    panel.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    panel.resize(1600, 2400)
    panel.show()
    for _ in range(3):
        _APP.processEvents()

    initial_tools_height = panel.mode_tools_stage.height()
    panel.pipeline_editor.setMinimumHeight(900)
    panel.pipeline_editor.updateGeometry()
    for _ in range(3):
        _APP.processEvents()

    assert panel.pipeline_stage.height() == (
        CV_PIPELINE_STAGE_MIN_HEIGHT + panel.pipeline_stage.HANDLE_HEIGHT
    )
    assert panel.pipeline_stage_scroll.verticalScrollBar().maximum() > 0
    assert panel.mode_tools_stage.height() == initial_tools_height

    panel.pipeline_stage.set_content_height(1200)
    for _ in range(3):
        _APP.processEvents()

    assert panel.pipeline_stage_scroll.verticalScrollBar().maximum() == 0
    assert panel.mode_tools_stage.height() == initial_tools_height
    panel.close()


def test_user_resizable_stage_drag_changes_its_own_height_hint(qtbot):
    stage = UserResizableStage(
        QWidget(),
        minimum_content_height=100,
        maximum_content_height=300,
    )
    qtbot.addWidget(stage)
    stage.resize(500, 108)
    stage.show()
    _APP.processEvents()

    handle = stage.resize_handle
    origin = handle.rect().center()
    QTest.mousePress(handle, Qt.MouseButton.LeftButton, pos=origin)
    QTest.mouseMove(handle, QPoint(origin.x(), origin.y() + 80))
    QTest.mouseRelease(
        handle,
        Qt.MouseButton.LeftButton,
        pos=QPoint(origin.x(), origin.y() + 80),
    )

    assert stage.sizeHint().height() == 188
    assert stage.minimum_content_height() == 100
    assert stage.maximum_content_height() == 300

    QTest.mouseDClick(handle, Qt.MouseButton.LeftButton, pos=origin)
    assert stage.sizeHint().height() == 108


def test_ground_robotics_workspace_actions_use_compact_width(qtbot):
    workspace = GroundRoboticsCvWorkspace(_build_panel_stub())
    qtbot.addWidget(workspace)

    assert all(
        button.maximumWidth() == MODE_WORKSPACE_ACTION_MAX_WIDTH
        for button in (
            workspace.prepare_promotion_patch_btn,
            workspace.apply_promotion_patch_btn,
            workspace.prepare_export_draft_btn,
            workspace.apply_export_draft_btn,
        )
    )


class _SettingsStub:
    def __init__(self, values=None):
        self._values = dict(values or {})
        cv_mode = str(self._values.get("cv.app_mode") or "general")
        self._values.setdefault("cv.app_mode", cv_mode)
        self._values.setdefault("selector.app_mode", cv_mode)

    def get_setting(self, key, default=None, expected_type=None):
        value = self._values.get(key, default)
        if expected_type is not None and value is not None and not isinstance(value, expected_type):
            return default
        return value

    def set_setting(self, key, value):
        self._values[key] = value
        return True


def _enable_uav_full_workflow_for_legacy_test(monkeypatch):
    status = {
        "cv_mode": "uav",
        "surface": "uav_cv_workspace",
        "maturity": "legacy_test_ready",
        "workflow_ready": True,
        "candidate_decision_ready": True,
        "canonical_markup_apply_ready": True,
        "legacy_production_workflow_ready": True,
        "blocked_reason": "",
        "safety_note": "Test-only ready status for dormant UAV workflow internals.",
    }
    monkeypatch.setattr(
        "screen_selector.cv.panel.uav_workspace.uav_workflow_status",
        lambda: dict(status),
    )
    monkeypatch.setattr(
        "screen_selector.cv.uav.agent_provider.uav_workflow_status",
        lambda: dict(status),
    )


def test_configure_cv_panel_layout_shows_industrial_workspace_in_industrial_mode(monkeypatch):
    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )

    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "industrial"})},
    )()
    panel.industrial_cv_plan = {
        "schema_version": "industrial-cv-plan.v1",
        "cv_mode": "industrial",
        "plan_id": "plan_ui",
        "actions": [{"action_id": "ia_1"}],
    }
    panel.industrial_cv_run = {
        "schema_version": "industrial-cv-run.v1",
        "run_id": "run_ui",
        "status": "completed",
        "diagnostics": [
            {
                "code": "operator_note",
                "message": "Review the measured edge.",
                "severity": "info",
                "plan_id": "plan_ui",
                "run_id": "run_ui",
                "action_id": "ia_1",
                "step_id": "measure",
                "step_type": "measure_contour",
                "required": {"review": "operator confirmation"},
                "found": {"review": "pending"},
                "safe_action": "Review the measured edge before export.",
            }
        ],
    }
    panel.industrial_cv_review_draft = {
        "schema_version": "industrial-cv-review-decision.v2",
        "decision_id": "review_ui",
        "decision": "accepted",
        "run_id": "run_ui",
    }
    panel.industrial_cv_export_draft = {
        "schema_version": "industrial-cv-export-manifest.v1",
        "run_id": "run_ui",
        "artifacts": [{"artifact_key": "report"}],
        "review_required": True,
    }
    panel.industrial_cv_collection_manifest = {
        "schema_version": "industrial-cv-collection.v1",
        "session_id": "session_ui",
        "samples": [
            {
                "sample_id": "sample-run_ui-s1",
                "label_trust": "reviewed",
                "usable_for_ml": True,
                "training_performed_by_screph": False,
            }
        ],
        "training_performed_by_screph": False,
        "metadata": {
            "collection_scope": "collection_only",
            "workflow_bypass": True,
            "workflow_status": {
                "workflow_ready": False,
                "blocked_reason": "industrial_core_workflow_not_ready",
            },
        },
    }

    _configure_layout_panel(panel)
    snapshot = panel.industrial_cv_workspace.refresh_from_panel()

    assert panel.industrial_cv_workspace.isHidden() is False
    assert isinstance(panel.industrial_cv_workspace.workspace_tabs, QTabWidget)
    assert panel.industrial_cv_workspace.workspace_tabs.count() == 4
    assert all(
        isinstance(panel.industrial_cv_workspace.workspace_tabs.widget(index), QScrollArea)
        for index in range(panel.industrial_cv_workspace.workspace_tabs.count())
    )
    assert panel.industrial_cv_workspace.plan_label.parentWidget() is panel.industrial_cv_workspace.plan_page_content
    assert panel.industrial_cv_workspace.review_candidates_panel.parentWidget() is panel.industrial_cv_workspace.candidates_page_content
    assert panel.industrial_cv_workspace.apply_preview_panel.parentWidget() is panel.industrial_cv_workspace.apply_page_content
    assert panel.industrial_cv_workspace.diagnostics_panel.parentWidget() is panel.industrial_cv_workspace.diagnostics_page_content
    industrial_action_buttons = (
        panel.industrial_cv_workspace.run_plan_btn,
        panel.industrial_cv_workspace.load_latest_run_btn,
        panel.industrial_cv_workspace.accept_review_candidate_btn,
        panel.industrial_cv_workspace.reject_review_candidate_btn,
        panel.industrial_cv_workspace.prepare_promotion_patch_btn,
        panel.industrial_cv_workspace.apply_promotion_patch_btn,
    )
    assert all(
        button.maximumWidth() == INDUSTRIAL_ACTION_BUTTON_MAX_WIDTH
        for button in industrial_action_buttons
    )
    assert snapshot["workflow"]["maturity"] == "foundation"
    assert snapshot["workflow"]["workflow_ready"] is False
    assert snapshot["plan"]["plan_id"] == "plan_ui"
    assert snapshot["plan"]["action_count"] == 1
    assert snapshot["run"]["status"] == "completed"
    assert snapshot["review_draft"]["decision"] == "accepted"
    assert snapshot["review_draft"]["review_target"]["target_kind"] == "run_ref"
    assert snapshot["export_draft"]["artifacts"] == 1
    assert snapshot["export_readiness"]["ready"] is False
    assert snapshot["export_readiness"]["state"] == "blocked"
    assert "markup_refs_ref_missing" in snapshot["export_readiness"]["reasons"]
    assert "type_catalog_id_missing" in snapshot["export_readiness"]["reasons"]
    assert "workflow_not_ready" in snapshot["export_readiness"]["reasons"]
    assert "plan_ui" in panel.industrial_cv_workspace.plan_label.text()
    assert "run_ui" in panel.industrial_cv_workspace.run_label.text()
    assert snapshot["diagnostics"]["contract_missing"] == 0
    assert "operator_note" in panel.industrial_cv_workspace.diagnostics_label.text()
    assert "Review the measured edge." in (
        panel.industrial_cv_workspace.diagnostics_label.text()
    )
    assert "Review the measured edge before export." in (
        panel.industrial_cv_workspace.diagnostics_label.text()
    )
    assert "contract_missing=0" in (
        panel.industrial_cv_workspace.diagnostics_label.text()
    )
    diagnostics_panel = panel.industrial_cv_workspace.diagnostics_panel
    assert diagnostics_panel.table.rowCount() == 1
    assert diagnostics_panel.current_diagnostic()["code"] == "operator_note"
    assert "required={\"review\":\"operator confirmation\"}" in (
        diagnostics_panel.details_view.toPlainText()
    )
    incomplete_index = diagnostics_panel.severity_filter.findData("incomplete")
    diagnostics_panel.severity_filter.setCurrentIndex(incomplete_index)
    assert diagnostics_panel.table.rowCount() == 0
    assert "No diagnostics match the filter" in (
        diagnostics_panel.details_view.toPlainText()
    )
    assert "full_workflow=false" in panel.industrial_cv_workspace.workflow_label.text()
    assert "markup_refs=no" in panel.industrial_cv_workspace.export_label.text()
    assert "ready=false" in panel.industrial_cv_workspace.export_readiness_label.text()
    assert snapshot["collection_manifest"]["state"] == "restricted"
    assert "scope=collection_only" in panel.industrial_cv_workspace.collection_label.text()
    assert "reviewed_workflow_bypass" in (
        panel.industrial_cv_workspace.collection_label.text()
    )


def test_industrial_workspace_run_plan_requires_explicit_inputs(monkeypatch):
    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )

    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "industrial"})},
    )()
    panel.industrial_cv_plan = {
        "schema_version": "industrial-cv-plan.v1",
        "cv_mode": "industrial",
        "plan_id": "industrial_missing_inputs",
        "actions": [
            {
                "action_id": "action_measure",
                "action_type": "measure_distance",
                "source_ref": "frame_1",
                "steps": [
                    {
                        "id": "threshold",
                        "step_type": "threshold_mask",
                        "params": {"method": "fixed", "threshold": 100},
                    }
                ],
            }
        ],
    }
    warnings = []
    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda parent, title, message: warnings.append((parent, title, message)),
    )

    _configure_layout_panel(panel)
    retranslate_panel(panel)
    run = _run_industrial_plan(panel)

    assert run == {}
    assert len(warnings) == 1
    assert warnings[0][1] == "Industrial plan run failed"
    assert "Industrial inputs are missing" in warnings[0][2]
    assert not getattr(panel, "industrial_cv_persistence_diagnostics", [])


def test_industrial_workspace_run_plan_persistence_failure_is_visible(
    monkeypatch,
    tmp_path,
):
    from screen_selector.cv.industrial import run_repository

    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )

    image = np.zeros((64, 96, 3), dtype=np.uint8)
    cv2.rectangle(image, (12, 10), (42, 34), (255, 255, 255), -1)
    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "industrial"})},
    )()
    panel.industrial_cv_store_root = tmp_path / "industrial_cv_store"
    panel.industrial_cv_session_id = "session_industrial_ui"
    panel.industrial_cv_run_id = "run_industrial_trace_failure_ui"
    panel.industrial_cv_input_frames = {"frame_1": image}
    panel.industrial_cv_run = {
        "schema_version": "industrial-cv-run.v1",
        "run_id": "old_run_should_not_survive_failure",
        "status": "completed",
    }
    panel.industrial_cv_markup_refs = {
        "schema_version": "industrial-markup-refs.v1",
        "type_catalog_id": "industrial",
        "summary": {"candidate_count": 99},
        "refs": [],
    }
    panel.industrial_cv_markup_refs_ref = "runs/old/artifacts/markup_refs.json"
    panel.industrial_cv_plan = {
        "schema_version": "industrial-cv-plan.v1",
        "cv_mode": "industrial",
        "plan_id": "industrial_trace_failure_ui",
        "actions": [
            {
                "action_id": "action_measure",
                "action_type": "measure_distance",
                "source_ref": "frame_1",
                "steps": [
                    {
                        "id": "threshold",
                        "step_type": "threshold_mask",
                        "params": {"method": "fixed", "threshold": 100},
                    },
                    {
                        "id": "contours",
                        "step_type": "find_contours",
                        "params": {"area_min": 10},
                    },
                    {
                        "id": "measure",
                        "step_type": "measure_contour",
                        "params": {"selection_policy": "largest"},
                    },
                    {"id": "emit", "step_type": "emit_result"},
                ],
            }
        ],
    }
    warnings = []
    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda parent, title, message: warnings.append((parent, title, message)),
    )
    original_write = run_repository._write_json_atomic

    def fail_trace_write(path, payload):
        if path.name == "trace.json":
            raise OSError("trace storage is unavailable")
        return original_write(path, payload)

    monkeypatch.setattr(
        run_repository,
        "_write_json_atomic",
        fail_trace_write,
    )

    _configure_layout_panel(panel)
    failed_run = _run_industrial_plan(panel)
    failed_snapshot = panel.industrial_cv_workspace.refresh_from_panel()

    assert failed_run == {}
    assert len(warnings) == 1
    assert warnings[0][1] == "Industrial persistence failed"
    assert "trace_write_failed" in warnings[0][2]
    assert failed_snapshot["run"]["available"] is False
    assert panel.industrial_cv_run == {}
    assert panel.industrial_cv_markup_refs == {}
    assert panel.industrial_cv_markup_refs_ref == ""
    diagnostic = failed_snapshot["diagnostics"]["rows"][0]
    assert diagnostic["code"] == "trace_write_failed"
    assert diagnostic["diagnostic_source"] == "persistence"
    assert diagnostic["found"]["error"] == "trace storage is unavailable"
    assert "Do not review or export this run" in diagnostic["safe_action"]
    diagnostics_panel = panel.industrial_cv_workspace.diagnostics_panel
    assert diagnostics_panel.table.rowCount() == 1
    assert diagnostics_panel.current_diagnostic()["code"] == "trace_write_failed"
    assert "trace storage is unavailable" in diagnostics_panel.details_view.toPlainText()
    assert not (
        panel.industrial_cv_store_root
        / "runs"
        / "run_industrial_trace_failure_ui"
        / "run.json"
    ).exists()

    monkeypatch.setattr(
        run_repository,
        "_write_json_atomic",
        original_write,
    )
    recovered_run = _run_industrial_plan(panel)
    recovered_snapshot = panel.industrial_cv_workspace.refresh_from_panel()

    assert recovered_run["run_id"] == "run_industrial_trace_failure_ui"
    assert recovered_run["artifact_refs"]["trace"] == "trace.json"
    assert recovered_snapshot["run"]["available"] is True
    assert recovered_snapshot["diagnostics"]["available"] is False
    assert recovered_snapshot["candidate_source_preview"]["state"] == "ready"
    assert recovered_snapshot["candidate_source_preview"]["source_ref"] == "frame_1"
    assert recovered_snapshot["candidate_source_preview"]["overlay_available"] is True
    assert (
        panel.industrial_cv_workspace.candidate_source_preview_panel.preview_label.pixmap()
        is not None
    )
    assert panel.industrial_cv_persistence_diagnostics == []
    assert panel.industrial_cv_stored_run["run_ref"].endswith("run.json")
    assert len(warnings) == 1


def test_industrial_workspace_load_latest_run_restores_persisted_state(
    monkeypatch,
    tmp_path,
):
    from screen_selector.cv.industrial.domain.promotion_audit import (
        IndustrialPromotionApplyAudit,
    )
    from screen_selector.cv.industrial.domain.review import IndustrialReviewDecision
    from screen_selector.cv.industrial.store import IndustrialCvRunStore

    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )

    image = np.zeros((64, 96, 3), dtype=np.uint8)
    cv2.rectangle(image, (12, 10), (42, 34), (255, 255, 255), -1)
    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "industrial"})},
    )()
    panel.industrial_cv_store_root = tmp_path / "industrial_cv_store"
    panel.industrial_cv_session_id = "session_industrial_load_latest_ui"
    panel.industrial_cv_run_id = "run_industrial_load_latest_ui"
    panel.industrial_cv_input_frames = {"frame_1": image}
    panel.industrial_cv_plan = {
        "schema_version": "industrial-cv-plan.v1",
        "cv_mode": "industrial",
        "plan_id": "industrial_load_latest_ui",
        "actions": [
            {
                "action_id": "action_measure",
                "action_type": "measure_component",
                "source_ref": "frame_1",
                "steps": [
                    {
                        "id": "threshold",
                        "step_type": "threshold_mask",
                        "params": {"method": "fixed", "threshold": 100},
                    },
                    {
                        "id": "components",
                        "step_type": "connected_components",
                        "params": {"area_min": 10},
                    },
                    {
                        "id": "contours",
                        "step_type": "find_contours",
                        "params": {"area_min": 10},
                    },
                    {
                        "id": "measure",
                        "step_type": "measure_contour",
                        "params": {"selection_policy": "largest"},
                    },
                    {"id": "emit", "step_type": "emit_result"},
                ],
            }
        ],
    }
    warnings = []
    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda parent, title, message: warnings.append((parent, title, message)),
    )

    _configure_layout_panel(panel)
    run = _run_industrial_plan(panel)
    store = IndustrialCvRunStore.at(
        panel.industrial_cv_store_root,
        session_id=panel.industrial_cv_session_id,
    )
    stored = dict(panel.industrial_cv_stored_run)
    markup_refs = dict(panel.industrial_cv_markup_refs)
    markup_ref = markup_refs["refs"][0]
    review = store.append_review_decision(
        IndustrialReviewDecision(
            decision_id="review_industrial_load_latest_ui",
            run_id=run["run_id"],
            run_ref=stored["run_ref"],
            artifact_ref=run["artifact_refs"]["markup_refs"],
            markup_candidate_id=markup_ref["markup_candidate_id"],
            decision="accepted",
            notes="accepted for persisted UI load",
            metadata={
                "audit": {
                    "confirmed": True,
                    "actor_id": "operator_1",
                    "confirmed_at": "2026-07-08T12:00:00Z",
                    "context_revision": "sha256:load_latest_review_context",
                    "confirmation_id": "confirm_review_load_latest_ui",
                    "plan_id": "industrial_load_latest_ui",
                    "markup_refs_ref": stored["markup_refs_ref"],
                    "artifact_ref": run["artifact_refs"]["markup_refs"],
                    "source": "test.review_confirmation",
                }
            },
            training_performed_by_screph=False,
        ),
    )
    review_audit = store.list_review_decision_audits()[0]
    audit = store.append_promotion_apply_audit(
        IndustrialPromotionApplyAudit.from_dict(
            {
                "schema_version": "industrial-markup-promotion-audit.v2",
                "audit_id": "applied_industrial_load_latest_ui",
                "status": "applied",
                "run_id": run["run_id"],
                "run_ref": stored["run_ref"],
                "plan_id": "industrial_load_latest_ui",
                "markup_refs_ref": stored["markup_refs_ref"],
                "evidence_ref": (
                    markup_ref.get("source_artifact_ref")
                    or stored["markup_refs_ref"]
                ),
                "target_kind": "element",
                "target_ref": "industrial_loaded_element",
                "element_id": "industrial_loaded_element",
                "candidate_id": markup_ref["markup_candidate_id"],
                "decision_id": review.decision_id,
                "patch_revision": "sha256:load_latest_patch",
                "context_revision": "sha256:load_latest_context",
                "confirmation_id": "confirm_load_latest_apply",
                "actor": "operator_1",
                "confirmed_at": "2026-07-08T12:00:00Z",
                "applied_at": "2026-07-08T12:00:01Z",
                "repair_note": (
                    "Manual repair required; automatic revert is not supported."
                ),
            }
        ),
    )
    store.write_export_manifest(
        run_id=run["run_id"],
        artifact_keys=("markup_refs",),
        require_review=True,
        allow_workflow_not_ready=True,
    )
    store.write_collection_manifest(
        run_id=run["run_id"],
        label_trust="unreviewed",
    )

    panel.industrial_cv_run = {"run_id": "stale_run"}
    panel.industrial_cv_plan = {
        "schema_version": "industrial-cv-plan.v1",
        "cv_mode": "industrial",
        "plan_id": "stale_plan",
        "actions": [],
    }
    panel.industrial_cv_stored_run = {"run_ref": "runs/stale/run.json"}
    panel.industrial_cv_markup_refs = {"summary": {"candidate_count": 99}, "refs": []}
    panel.industrial_cv_markup_refs_ref = "runs/stale/artifacts/markup_refs.json"
    panel.industrial_cv_review_decision = {"decision_id": "stale_review"}
    panel.industrial_cv_review_audit_result = {"audit_id": "stale_review_audit"}
    panel.industrial_cv_export_manifest = {"run_id": "stale_run"}
    panel.industrial_cv_collection_manifest = {"session_id": "stale_session"}
    panel.industrial_cv_markup_promotion_patch = {"markup_candidate_id": "stale"}
    panel.industrial_cv_markup_promotion_result = {"element_id": "stale"}
    panel.industrial_cv_markup_promotion_audit_result = {"audit_id": "stale"}
    panel.industrial_cv_persistence_diagnostics = [
        {
            "code": "stale_persistence_error",
            "severity": "error",
            "message": "stale",
        }
    ]
    panel.industrial_cv_last_load_latest_error = {"code": "stale_load_error"}
    panel.industrial_cv_input_frames = {}

    loaded = _load_latest_industrial_run(panel)
    snapshot = panel.industrial_cv_workspace.refresh_from_panel()

    assert warnings == []
    assert loaded["run_id"] == "run_industrial_load_latest_ui"
    assert panel.industrial_cv_plan["plan_id"] == "industrial_load_latest_ui"
    assert panel.industrial_cv_run["run_id"] == loaded["run_id"]
    assert panel.industrial_cv_stored_run["run_ref"] == stored["run_ref"]
    assert panel.industrial_cv_stored_run["plan_ref"] == stored["plan_ref"]
    assert panel.industrial_cv_stored_run["markup_refs_ref"] == stored["markup_refs_ref"]
    assert panel.industrial_cv_markup_refs_ref == stored["markup_refs_ref"]
    assert panel.industrial_cv_markup_refs["summary"]["candidate_count"] >= 1
    assert panel.industrial_cv_review_decision["decision_id"] == review.decision_id
    assert panel.industrial_cv_review_audit_result["audit_id"] == (
        review_audit.audit_id
    )
    assert panel.industrial_cv_review_audit_result["persistence"] == {
        "status": "persisted",
        "ref": f"review/audits.jsonl#{review_audit.audit_id}",
    }
    assert panel.industrial_cv_export_manifest["run_id"] == loaded["run_id"]
    assert panel.industrial_cv_collection_manifest["session_id"] == (
        panel.industrial_cv_session_id
    )
    assert panel.industrial_cv_export_draft == {}
    assert panel.industrial_cv_markup_promotion_patch == {}
    assert panel.industrial_cv_markup_promotion_result["element_id"] == (
        "industrial_loaded_element"
    )
    assert panel.industrial_cv_markup_promotion_audit_result["audit_id"] == (
        audit.audit_id
    )
    assert panel.industrial_cv_markup_promotion_audit_result["persistence"] == {
        "status": "persisted",
        "ref": f"promotion/apply_audits.jsonl#{audit.audit_id}",
    }
    assert panel.industrial_cv_persistence_diagnostics == []
    assert panel.industrial_cv_last_load_latest_error == {}
    assert snapshot["run"]["available"] is True
    assert snapshot["plan"]["plan_id"] == "industrial_load_latest_ui"
    assert snapshot["markup_refs"]["markup_refs_ref"] == stored["markup_refs_ref"]
    assert snapshot["review_draft"]["state"] == "decision"
    assert snapshot["review_draft"]["decision_id"] == review.decision_id
    assert snapshot["review_draft"]["audit_available"] is True
    assert snapshot["review_draft"]["audit_persistence_status"] == "persisted"
    assert snapshot["export_draft"]["available"] is True
    assert snapshot["export_readiness"]["state"] == "blocked"
    assert "workflow_not_ready" in snapshot["export_readiness"]["reasons"]
    assert snapshot["collection_manifest"]["state"] == "collected"
    assert snapshot["promotion_patch"]["state"] == "applied"
    assert snapshot["promotion_patch"]["element_id"] == "industrial_loaded_element"
    assert snapshot["promotion_patch"]["audit_persistence_status"] == "persisted"
    assert snapshot["candidate_source_preview"]["state"] == "ready"
    assert snapshot["candidate_source_preview"]["source_kind"] == (
        "persisted_artifact"
    )
    assert snapshot["candidate_source_preview"]["source_artifact_ref"].startswith(
        "artifacts/sources/"
    )
    assert (
        panel.industrial_cv_workspace.candidate_source_preview_panel.preview_label.pixmap()
        is not None
    )


def test_industrial_workspace_load_latest_run_error_is_visible(monkeypatch):
    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )

    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "industrial"})},
    )()
    warnings = []
    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda parent, title, message: warnings.append((parent, title, message)),
    )

    _configure_layout_panel(panel)
    panel.industrial_cv_run = {"run_id": "stale_run"}
    panel.industrial_cv_run_result = object()
    panel.industrial_cv_stored_run = {"run_ref": "runs/stale/run.json"}
    panel.industrial_cv_markup_refs = {"run_id": "stale_run"}
    panel.industrial_cv_markup_refs_ref = "runs/stale/artifacts/markup_refs.json"
    panel.industrial_cv_review_decision = {"run_id": "stale_run"}
    panel.industrial_cv_export_manifest = {"run_id": "stale_run"}
    panel.industrial_cv_collection_manifest = {"samples": [{"run_id": "stale_run"}]}
    loaded = _load_latest_industrial_run(panel)
    snapshot = panel.industrial_cv_workspace.refresh_from_panel()

    assert loaded == {}
    assert len(warnings) == 1
    assert warnings[0][1] == "Load latest Industrial run failed"
    assert "requires store_root and session_id" in warnings[0][2]
    assert panel.industrial_cv_run == {}
    assert panel.industrial_cv_plan == {}
    assert panel.industrial_cv_run_result is None
    assert panel.industrial_cv_stored_run == {}
    assert panel.industrial_cv_markup_refs == {}
    assert panel.industrial_cv_markup_refs_ref == ""
    assert panel.industrial_cv_review_decision == {}
    assert panel.industrial_cv_export_manifest == {}
    assert panel.industrial_cv_collection_manifest == {}
    assert snapshot["run"]["available"] is False
    assert snapshot["plan"]["available"] is False
    assert snapshot["diagnostics"]["available"] is True
    diagnostic = snapshot["diagnostics"]["rows"][0]
    assert diagnostic["code"] == "load_latest_context_missing"
    assert diagnostic["diagnostic_source"] == "load_latest"
    assert diagnostic["required"]["store_root"] == "explicit Industrial store root"
    assert diagnostic["found"]["store_root_configured"] is False
    assert "industrial_cv_store_root" in diagnostic["safe_action"]
    diagnostics_panel = panel.industrial_cv_workspace.diagnostics_panel
    assert diagnostics_panel.table.rowCount() == 1
    assert diagnostics_panel.current_diagnostic()["code"] == (
        "load_latest_context_missing"
    )
    assert "industrial_cv_session_id" in diagnostics_panel.details_view.toPlainText()


def test_industrial_workspace_load_latest_run_manifest_mismatch_is_visible(
    monkeypatch,
    tmp_path,
):
    from screen_selector.cv.industrial.store import IndustrialCvRunStore

    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )

    image = np.zeros((64, 96, 3), dtype=np.uint8)
    cv2.rectangle(image, (12, 10), (42, 34), (255, 255, 255), -1)
    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "industrial"})},
    )()
    panel.industrial_cv_store_root = tmp_path / "industrial_cv_store"
    panel.industrial_cv_session_id = "session_industrial_load_mismatch_ui"
    panel.industrial_cv_input_frames = {"frame_1": image}
    panel.industrial_cv_plan = {
        "schema_version": "industrial-cv-plan.v1",
        "cv_mode": "industrial",
        "plan_id": "industrial_load_mismatch_ui",
        "actions": [
            {
                "action_id": "action_measure",
                "action_type": "measure_component",
                "source_ref": "frame_1",
                "steps": [
                    {
                        "id": "threshold",
                        "step_type": "threshold_mask",
                        "params": {"method": "fixed", "threshold": 100},
                    },
                    {
                        "id": "components",
                        "step_type": "connected_components",
                        "params": {"area_min": 10},
                    },
                    {"id": "emit", "step_type": "emit_result"},
                ],
            }
        ],
    }
    warnings = []
    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda parent, title, message: warnings.append((parent, title, message)),
    )

    _configure_layout_panel(panel)
    panel.industrial_cv_run_id = "run_industrial_load_mismatch_old"
    old_run = _run_industrial_plan(panel)
    store = IndustrialCvRunStore.at(
        panel.industrial_cv_store_root,
        session_id=panel.industrial_cv_session_id,
    )
    store.write_export_manifest(
        run_id=old_run["run_id"],
        artifact_keys=("markup_refs",),
        require_review=False,
        allow_workflow_not_ready=True,
    )
    panel.industrial_cv_run_id = "run_industrial_load_mismatch_latest"
    latest_run = _run_industrial_plan(panel)
    assert warnings == []

    panel.industrial_cv_run = {"run_id": "stale_run"}
    panel.industrial_cv_run_result = object()
    panel.industrial_cv_stored_run = {"run_ref": "runs/stale/run.json"}
    panel.industrial_cv_markup_refs = {"run_id": "stale_run"}
    panel.industrial_cv_markup_refs_ref = "runs/stale/artifacts/markup_refs.json"
    panel.industrial_cv_review_decision = {"run_id": "stale_run"}
    panel.industrial_cv_export_manifest = {"run_id": "stale_run"}
    panel.industrial_cv_collection_manifest = {"samples": [{"run_id": "stale_run"}]}
    panel.industrial_cv_persistence_diagnostics = []

    loaded = _load_latest_industrial_run(panel)
    snapshot = panel.industrial_cv_workspace.refresh_from_panel()

    assert loaded == {}
    assert len(warnings) == 1
    assert warnings[0][1] == "Load latest Industrial run failed"
    assert "run_id mismatch" in warnings[0][2]
    assert old_run["run_id"] in warnings[0][2]
    assert latest_run["run_id"] in warnings[0][2]
    assert panel.industrial_cv_run == {}
    assert panel.industrial_cv_plan == {}
    assert panel.industrial_cv_run_result is None
    assert panel.industrial_cv_stored_run == {}
    assert panel.industrial_cv_markup_refs == {}
    assert panel.industrial_cv_markup_refs_ref == ""
    assert panel.industrial_cv_review_decision == {}
    assert panel.industrial_cv_export_manifest == {}
    assert panel.industrial_cv_collection_manifest == {}
    assert snapshot["run"]["available"] is False
    assert snapshot["plan"]["available"] is False
    diagnostic = snapshot["diagnostics"]["rows"][0]
    assert diagnostic["code"] == "load_latest_manifest_mismatch"
    assert diagnostic["diagnostic_source"] == "load_latest"
    assert diagnostic["required"]["sidecar_manifest"] == (
        "same run_id and plan_id as the latest Industrial run"
    )
    assert old_run["run_id"] in diagnostic["found"]["error"]
    assert latest_run["run_id"] in diagnostic["found"]["error"]
    assert "Repair or regenerate" in diagnostic["safe_action"]
    diagnostics_panel = panel.industrial_cv_workspace.diagnostics_panel
    assert diagnostics_panel.table.rowCount() == 1
    assert diagnostics_panel.current_diagnostic()["code"] == (
        "load_latest_manifest_mismatch"
    )
    assert "run_id mismatch" in diagnostics_panel.details_view.toPlainText()


def test_industrial_workspace_load_latest_run_markup_refs_mismatch_is_visible(
    monkeypatch,
    tmp_path,
):
    from screen_selector.cv.industrial.store import IndustrialCvRunStore

    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )

    image = np.zeros((64, 96, 3), dtype=np.uint8)
    cv2.rectangle(image, (12, 10), (42, 34), (255, 255, 255), -1)
    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "industrial"})},
    )()
    panel.industrial_cv_store_root = tmp_path / "industrial_cv_store"
    panel.industrial_cv_session_id = "session_industrial_markup_mismatch_ui"
    panel.industrial_cv_input_frames = {"frame_1": image}
    panel.industrial_cv_plan = {
        "schema_version": "industrial-cv-plan.v1",
        "cv_mode": "industrial",
        "plan_id": "industrial_markup_mismatch_ui",
        "actions": [
            {
                "action_id": "action_measure",
                "action_type": "measure_component",
                "source_ref": "frame_1",
                "steps": [
                    {
                        "id": "threshold",
                        "step_type": "threshold_mask",
                        "params": {"method": "fixed", "threshold": 100},
                    },
                    {
                        "id": "components",
                        "step_type": "connected_components",
                        "params": {"area_min": 10},
                    },
                    {"id": "emit", "step_type": "emit_result"},
                ],
            }
        ],
    }
    warnings = []
    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda parent, title, message: warnings.append((parent, title, message)),
    )

    _configure_layout_panel(panel)
    panel.industrial_cv_run_id = "run_industrial_markup_mismatch_old"
    old_run = _run_industrial_plan(panel)
    store = IndustrialCvRunStore.at(
        panel.industrial_cv_store_root,
        session_id=panel.industrial_cv_session_id,
    )
    panel.industrial_cv_run_id = "run_industrial_markup_mismatch_latest"
    latest_run = _run_industrial_plan(panel)
    markup_refs_path = (
        store.layout.root
        / "runs"
        / latest_run["run_id"]
        / "artifacts"
        / "markup_refs.json"
    )
    markup_payload = json.loads(markup_refs_path.read_text(encoding="utf-8"))
    markup_payload["run_id"] = old_run["run_id"]
    for item in list(markup_payload.get("refs") or []):
        if isinstance(item, dict):
            item["run_id"] = old_run["run_id"]
    markup_refs_path.write_text(
        json.dumps(markup_payload, ensure_ascii=True, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    assert warnings == []

    panel.industrial_cv_run = {"run_id": "stale_run"}
    panel.industrial_cv_run_result = object()
    panel.industrial_cv_stored_run = {"run_ref": "runs/stale/run.json"}
    panel.industrial_cv_markup_refs = {"run_id": "stale_run"}
    panel.industrial_cv_markup_refs_ref = "runs/stale/artifacts/markup_refs.json"
    panel.industrial_cv_review_decision = {"run_id": "stale_run"}
    panel.industrial_cv_export_manifest = {"run_id": "stale_run"}
    panel.industrial_cv_collection_manifest = {"samples": [{"run_id": "stale_run"}]}
    panel.industrial_cv_persistence_diagnostics = []

    loaded = _load_latest_industrial_run(panel)
    snapshot = panel.industrial_cv_workspace.refresh_from_panel()

    assert loaded == {}
    assert len(warnings) == 1
    assert warnings[0][1] == "Load latest Industrial run failed"
    assert "markup_refs run_id mismatch" in warnings[0][2]
    assert old_run["run_id"] in warnings[0][2]
    assert latest_run["run_id"] in warnings[0][2]
    assert panel.industrial_cv_run == {}
    assert panel.industrial_cv_run_result is None
    assert panel.industrial_cv_stored_run == {}
    assert panel.industrial_cv_markup_refs == {}
    assert panel.industrial_cv_markup_refs_ref == ""
    assert panel.industrial_cv_review_decision == {}
    assert panel.industrial_cv_export_manifest == {}
    assert panel.industrial_cv_collection_manifest == {}
    assert snapshot["run"]["available"] is False
    diagnostic = snapshot["diagnostics"]["rows"][0]
    assert diagnostic["code"] == "load_latest_manifest_mismatch"
    assert diagnostic["diagnostic_source"] == "load_latest"
    assert diagnostic["required"]["sidecar_manifest"] == (
        "same run_id and plan_id as the latest Industrial run"
    )
    assert "markup_refs run_id mismatch" in diagnostic["found"]["error"]
    assert old_run["run_id"] in diagnostic["found"]["error"]
    assert latest_run["run_id"] in diagnostic["found"]["error"]
    diagnostics_panel = panel.industrial_cv_workspace.diagnostics_panel
    assert diagnostics_panel.table.rowCount() == 1
    assert diagnostics_panel.current_diagnostic()["code"] == (
        "load_latest_manifest_mismatch"
    )
    assert "markup_refs run_id mismatch" in diagnostics_panel.details_view.toPlainText()


def test_industrial_workspace_load_latest_run_markup_refs_plan_mismatch_is_visible(
    monkeypatch,
    tmp_path,
):
    from screen_selector.cv.industrial.store import IndustrialCvRunStore

    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )

    image = np.zeros((64, 96, 3), dtype=np.uint8)
    cv2.rectangle(image, (12, 10), (42, 34), (255, 255, 255), -1)
    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "industrial"})},
    )()
    panel.industrial_cv_store_root = tmp_path / "industrial_cv_store"
    panel.industrial_cv_session_id = "session_industrial_markup_plan_mismatch_ui"
    panel.industrial_cv_input_frames = {"frame_1": image}
    panel.industrial_cv_plan = {
        "schema_version": "industrial-cv-plan.v1",
        "cv_mode": "industrial",
        "plan_id": "industrial_markup_plan_mismatch_ui",
        "actions": [
            {
                "action_id": "action_measure",
                "action_type": "measure_component",
                "source_ref": "frame_1",
                "steps": [
                    {
                        "id": "threshold",
                        "step_type": "threshold_mask",
                        "params": {"method": "fixed", "threshold": 100},
                    },
                    {
                        "id": "components",
                        "step_type": "connected_components",
                        "params": {"area_min": 10},
                    },
                    {"id": "emit", "step_type": "emit_result"},
                ],
            }
        ],
    }
    warnings = []
    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda parent, title, message: warnings.append((parent, title, message)),
    )

    _configure_layout_panel(panel)
    panel.industrial_cv_run_id = "run_industrial_markup_plan_mismatch"
    latest_run = _run_industrial_plan(panel)
    store = IndustrialCvRunStore.at(
        panel.industrial_cv_store_root,
        session_id=panel.industrial_cv_session_id,
    )
    markup_refs_path = (
        store.layout.root
        / "runs"
        / latest_run["run_id"]
        / "artifacts"
        / "markup_refs.json"
    )
    wrong_plan_id = "industrial_markup_plan_mismatch_other"
    markup_payload = json.loads(markup_refs_path.read_text(encoding="utf-8"))
    markup_payload["plan_id"] = wrong_plan_id
    markup_refs_path.write_text(
        json.dumps(markup_payload, ensure_ascii=True, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    assert warnings == []

    panel.industrial_cv_run = {"run_id": "stale_run", "plan_id": "stale_plan"}
    panel.industrial_cv_run_result = object()
    panel.industrial_cv_stored_run = {"run_ref": "runs/stale/run.json"}
    panel.industrial_cv_markup_refs = {"run_id": "stale_run", "plan_id": "stale_plan"}
    panel.industrial_cv_markup_refs_ref = "runs/stale/artifacts/markup_refs.json"
    panel.industrial_cv_review_decision = {"run_id": "stale_run"}
    panel.industrial_cv_export_manifest = {"run_id": "stale_run"}
    panel.industrial_cv_collection_manifest = {"samples": [{"run_id": "stale_run"}]}
    panel.industrial_cv_persistence_diagnostics = []

    loaded = _load_latest_industrial_run(panel)
    snapshot = panel.industrial_cv_workspace.refresh_from_panel()

    assert loaded == {}
    assert len(warnings) == 1
    assert warnings[0][1] == "Load latest Industrial run failed"
    assert "markup_refs plan_id mismatch" in warnings[0][2]
    assert latest_run["plan_id"] in warnings[0][2]
    assert wrong_plan_id in warnings[0][2]
    assert panel.industrial_cv_run == {}
    assert panel.industrial_cv_run_result is None
    assert panel.industrial_cv_stored_run == {}
    assert panel.industrial_cv_markup_refs == {}
    assert panel.industrial_cv_markup_refs_ref == ""
    assert panel.industrial_cv_review_decision == {}
    assert panel.industrial_cv_export_manifest == {}
    assert panel.industrial_cv_collection_manifest == {}
    assert snapshot["run"]["available"] is False
    diagnostic = snapshot["diagnostics"]["rows"][0]
    assert diagnostic["code"] == "load_latest_manifest_mismatch"
    assert diagnostic["diagnostic_source"] == "load_latest"
    assert diagnostic["required"]["sidecar_manifest"] == (
        "same run_id and plan_id as the latest Industrial run"
    )
    assert "markup_refs plan_id mismatch" in diagnostic["found"]["error"]
    assert latest_run["plan_id"] in diagnostic["found"]["error"]
    assert wrong_plan_id in diagnostic["found"]["error"]
    assert "Repair or regenerate" in diagnostic["safe_action"]
    diagnostics_panel = panel.industrial_cv_workspace.diagnostics_panel
    assert diagnostics_panel.table.rowCount() == 1
    assert diagnostics_panel.current_diagnostic()["code"] == (
        "load_latest_manifest_mismatch"
    )
    assert "markup_refs plan_id mismatch" in diagnostics_panel.details_view.toPlainText()


def test_industrial_workspace_load_latest_run_markup_refs_ref_missing_is_visible(
    monkeypatch,
    tmp_path,
):
    from screen_selector.cv.industrial.store import IndustrialCvRunStore

    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )

    image = np.zeros((64, 96, 3), dtype=np.uint8)
    cv2.rectangle(image, (12, 10), (42, 34), (255, 255, 255), -1)
    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "industrial"})},
    )()
    panel.industrial_cv_store_root = tmp_path / "industrial_cv_store"
    panel.industrial_cv_session_id = "session_industrial_markup_refs_missing_ui"
    panel.industrial_cv_input_frames = {"frame_1": image}
    panel.industrial_cv_plan = {
        "schema_version": "industrial-cv-plan.v1",
        "cv_mode": "industrial",
        "plan_id": "industrial_markup_refs_missing_ui",
        "actions": [
            {
                "action_id": "action_measure",
                "action_type": "measure_component",
                "source_ref": "frame_1",
                "steps": [
                    {
                        "id": "threshold",
                        "step_type": "threshold_mask",
                        "params": {"method": "fixed", "threshold": 100},
                    },
                    {
                        "id": "components",
                        "step_type": "connected_components",
                        "params": {"area_min": 10},
                    },
                    {"id": "emit", "step_type": "emit_result"},
                ],
            }
        ],
    }
    warnings = []
    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda parent, title, message: warnings.append((parent, title, message)),
    )

    _configure_layout_panel(panel)
    panel.industrial_cv_run_id = "run_industrial_markup_refs_missing"
    latest_run = _run_industrial_plan(panel)
    store = IndustrialCvRunStore.at(
        panel.industrial_cv_store_root,
        session_id=panel.industrial_cv_session_id,
    )
    run_path = store.layout.root / "runs" / latest_run["run_id"] / "run.json"
    run_payload = json.loads(run_path.read_text(encoding="utf-8"))
    run_payload["artifact_refs"].pop("markup_refs", None)
    run_path.write_text(
        json.dumps(run_payload, ensure_ascii=True, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    assert warnings == []

    panel.industrial_cv_run = {"run_id": "stale_run", "plan_id": "stale_plan"}
    panel.industrial_cv_run_result = object()
    panel.industrial_cv_stored_run = {"run_ref": "runs/stale/run.json"}
    panel.industrial_cv_markup_refs = {"run_id": "stale_run", "plan_id": "stale_plan"}
    panel.industrial_cv_markup_refs_ref = "runs/stale/artifacts/markup_refs.json"
    panel.industrial_cv_review_decision = {"run_id": "stale_run"}
    panel.industrial_cv_export_manifest = {"run_id": "stale_run"}
    panel.industrial_cv_collection_manifest = {"samples": [{"run_id": "stale_run"}]}
    panel.industrial_cv_persistence_diagnostics = []

    loaded = _load_latest_industrial_run(panel)
    snapshot = panel.industrial_cv_workspace.refresh_from_panel()

    assert loaded == {}
    assert len(warnings) == 1
    assert warnings[0][1] == "Load latest Industrial run failed"
    assert "markup_refs artifact ref is missing" in warnings[0][2]
    assert panel.industrial_cv_run == {}
    assert panel.industrial_cv_plan == {}
    assert panel.industrial_cv_run_result is None
    assert panel.industrial_cv_stored_run == {}
    assert panel.industrial_cv_markup_refs == {}
    assert panel.industrial_cv_markup_refs_ref == ""
    assert panel.industrial_cv_review_decision == {}
    assert panel.industrial_cv_export_manifest == {}
    assert panel.industrial_cv_collection_manifest == {}
    assert snapshot["run"]["available"] is False
    assert snapshot["plan"]["available"] is False
    diagnostic = snapshot["diagnostics"]["rows"][0]
    assert diagnostic["code"] == "load_latest_artifact_invalid"
    assert diagnostic["diagnostic_source"] == "load_latest"
    assert diagnostic["required"]["artifact"] == (
        "valid Industrial latest-run JSON artifacts"
    )
    assert "markup_refs artifact ref is missing" in diagnostic["found"]["error"]
    diagnostics_panel = panel.industrial_cv_workspace.diagnostics_panel
    assert diagnostics_panel.table.rowCount() == 1
    assert diagnostics_panel.current_diagnostic()["code"] == (
        "load_latest_artifact_invalid"
    )
    assert (
        "markup_refs artifact ref is missing"
        in diagnostics_panel.details_view.toPlainText()
    )


def test_industrial_workspace_load_latest_run_missing_plan_id_is_visible(
    monkeypatch,
    tmp_path,
):
    from screen_selector.cv.industrial.store import IndustrialCvRunStore

    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )

    image = np.zeros((64, 96, 3), dtype=np.uint8)
    cv2.rectangle(image, (12, 10), (42, 34), (255, 255, 255), -1)
    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "industrial"})},
    )()
    panel.industrial_cv_store_root = tmp_path / "industrial_cv_store"
    panel.industrial_cv_session_id = "session_industrial_missing_plan_ui"
    panel.industrial_cv_input_frames = {"frame_1": image}
    panel.industrial_cv_plan = {
        "schema_version": "industrial-cv-plan.v1",
        "cv_mode": "industrial",
        "plan_id": "industrial_missing_plan_ui",
        "actions": [
            {
                "action_id": "action_measure",
                "action_type": "measure_component",
                "source_ref": "frame_1",
                "steps": [
                    {
                        "id": "threshold",
                        "step_type": "threshold_mask",
                        "params": {"method": "fixed", "threshold": 100},
                    },
                    {
                        "id": "components",
                        "step_type": "connected_components",
                        "params": {"area_min": 10},
                    },
                    {"id": "emit", "step_type": "emit_result"},
                ],
            }
        ],
    }
    warnings = []
    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda parent, title, message: warnings.append((parent, title, message)),
    )

    _configure_layout_panel(panel)
    panel.industrial_cv_run_id = "run_industrial_missing_plan"
    latest_run = _run_industrial_plan(panel)
    store = IndustrialCvRunStore.at(
        panel.industrial_cv_store_root,
        session_id=panel.industrial_cv_session_id,
    )
    run_path = store.layout.root / "runs" / latest_run["run_id"] / "run.json"
    run_payload = json.loads(run_path.read_text(encoding="utf-8"))
    run_payload.pop("plan_id", None)
    run_path.write_text(
        json.dumps(run_payload, ensure_ascii=True, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    assert warnings == []

    panel.industrial_cv_run = {"run_id": "stale_run", "plan_id": "stale_plan"}
    panel.industrial_cv_run_result = object()
    panel.industrial_cv_stored_run = {"run_ref": "runs/stale/run.json"}
    panel.industrial_cv_markup_refs = {"run_id": "stale_run", "plan_id": "stale_plan"}
    panel.industrial_cv_markup_refs_ref = "runs/stale/artifacts/markup_refs.json"
    panel.industrial_cv_review_decision = {"run_id": "stale_run"}
    panel.industrial_cv_export_manifest = {"run_id": "stale_run"}
    panel.industrial_cv_collection_manifest = {"samples": [{"run_id": "stale_run"}]}
    panel.industrial_cv_persistence_diagnostics = []

    loaded = _load_latest_industrial_run(panel)
    snapshot = panel.industrial_cv_workspace.refresh_from_panel()

    assert loaded == {}
    assert len(warnings) == 1
    assert warnings[0][1] == "Load latest Industrial run failed"
    assert "missing plan_id" in warnings[0][2]
    assert panel.industrial_cv_run == {}
    assert panel.industrial_cv_plan == {}
    assert panel.industrial_cv_run_result is None
    assert panel.industrial_cv_stored_run == {}
    assert panel.industrial_cv_markup_refs == {}
    assert panel.industrial_cv_markup_refs_ref == ""
    assert panel.industrial_cv_review_decision == {}
    assert panel.industrial_cv_export_manifest == {}
    assert panel.industrial_cv_collection_manifest == {}
    assert snapshot["run"]["available"] is False
    assert snapshot["plan"]["available"] is False
    diagnostic = snapshot["diagnostics"]["rows"][0]
    assert diagnostic["code"] == "load_latest_artifact_invalid"
    assert diagnostic["diagnostic_source"] == "load_latest"
    assert diagnostic["required"]["artifact"] == (
        "valid Industrial latest-run JSON artifacts"
    )
    assert "missing plan_id" in diagnostic["found"]["error"]
    diagnostics_panel = panel.industrial_cv_workspace.diagnostics_panel
    assert diagnostics_panel.table.rowCount() == 1
    assert diagnostics_panel.current_diagnostic()["code"] == (
        "load_latest_artifact_invalid"
    )
    assert "missing plan_id" in diagnostics_panel.details_view.toPlainText()


def test_industrial_workspace_load_latest_run_run_schema_invalid_is_visible(
    monkeypatch,
    tmp_path,
):
    from screen_selector.cv.industrial.store import IndustrialCvRunStore

    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )

    image = np.zeros((64, 96, 3), dtype=np.uint8)
    cv2.rectangle(image, (12, 10), (42, 34), (255, 255, 255), -1)
    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "industrial"})},
    )()
    panel.industrial_cv_store_root = tmp_path / "industrial_cv_store"
    panel.industrial_cv_session_id = "session_industrial_run_schema_ui"
    panel.industrial_cv_input_frames = {"frame_1": image}
    panel.industrial_cv_plan = {
        "schema_version": "industrial-cv-plan.v1",
        "cv_mode": "industrial",
        "plan_id": "industrial_run_schema_ui",
        "actions": [
            {
                "action_id": "action_measure",
                "action_type": "measure_component",
                "source_ref": "frame_1",
                "steps": [
                    {
                        "id": "threshold",
                        "step_type": "threshold_mask",
                        "params": {"method": "fixed", "threshold": 100},
                    },
                    {
                        "id": "components",
                        "step_type": "connected_components",
                        "params": {"area_min": 10},
                    },
                    {"id": "emit", "step_type": "emit_result"},
                ],
            }
        ],
    }
    warnings = []
    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda parent, title, message: warnings.append((parent, title, message)),
    )

    _configure_layout_panel(panel)
    panel.industrial_cv_run_id = "run_industrial_run_schema"
    latest_run = _run_industrial_plan(panel)
    store = IndustrialCvRunStore.at(
        panel.industrial_cv_store_root,
        session_id=panel.industrial_cv_session_id,
    )
    run_path = store.layout.root / "runs" / latest_run["run_id"] / "run.json"
    bad_schema = "industrial-cv-run.v0"
    run_payload = json.loads(run_path.read_text(encoding="utf-8"))
    run_payload["schema_version"] = bad_schema
    run_path.write_text(
        json.dumps(run_payload, ensure_ascii=True, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    assert warnings == []

    panel.industrial_cv_plan = {
        "schema_version": "industrial-cv-plan.v1",
        "cv_mode": "industrial",
        "plan_id": "stale_plan",
        "actions": [],
    }
    panel.industrial_cv_run = {"run_id": "stale_run", "plan_id": "stale_plan"}
    panel.industrial_cv_run_result = object()
    panel.industrial_cv_stored_run = {"run_ref": "runs/stale/run.json"}
    panel.industrial_cv_markup_refs = {"run_id": "stale_run", "plan_id": "stale_plan"}
    panel.industrial_cv_markup_refs_ref = "runs/stale/artifacts/markup_refs.json"
    panel.industrial_cv_review_decision = {"run_id": "stale_run"}
    panel.industrial_cv_export_manifest = {"run_id": "stale_run"}
    panel.industrial_cv_collection_manifest = {"samples": [{"run_id": "stale_run"}]}
    panel.industrial_cv_persistence_diagnostics = []

    loaded = _load_latest_industrial_run(panel)
    snapshot = panel.industrial_cv_workspace.refresh_from_panel()

    assert loaded == {}
    assert len(warnings) == 1
    assert warnings[0][1] == "Load latest Industrial run failed"
    assert "unsupported schema_version" in warnings[0][2]
    assert bad_schema in warnings[0][2]
    assert panel.industrial_cv_run == {}
    assert panel.industrial_cv_plan == {}
    assert panel.industrial_cv_run_result is None
    assert panel.industrial_cv_stored_run == {}
    assert panel.industrial_cv_markup_refs == {}
    assert panel.industrial_cv_markup_refs_ref == ""
    assert panel.industrial_cv_review_decision == {}
    assert panel.industrial_cv_export_manifest == {}
    assert panel.industrial_cv_collection_manifest == {}
    assert snapshot["run"]["available"] is False
    assert snapshot["plan"]["available"] is False
    diagnostic = snapshot["diagnostics"]["rows"][0]
    assert diagnostic["code"] == "load_latest_artifact_invalid"
    assert diagnostic["diagnostic_source"] == "load_latest"
    assert diagnostic["required"]["artifact"] == (
        "valid Industrial latest-run JSON artifacts"
    )
    assert "unsupported schema_version" in diagnostic["found"]["error"]
    assert bad_schema in diagnostic["found"]["error"]
    diagnostics_panel = panel.industrial_cv_workspace.diagnostics_panel
    assert diagnostics_panel.table.rowCount() == 1
    assert diagnostics_panel.current_diagnostic()["code"] == (
        "load_latest_artifact_invalid"
    )
    assert "unsupported schema_version" in diagnostics_panel.details_view.toPlainText()


def test_industrial_workspace_load_latest_run_missing_status_is_visible(
    monkeypatch,
    tmp_path,
):
    from screen_selector.cv.industrial.store import IndustrialCvRunStore

    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )

    image = np.zeros((64, 96, 3), dtype=np.uint8)
    cv2.rectangle(image, (12, 10), (42, 34), (255, 255, 255), -1)
    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "industrial"})},
    )()
    panel.industrial_cv_store_root = tmp_path / "industrial_cv_store"
    panel.industrial_cv_session_id = "session_industrial_missing_status_ui"
    panel.industrial_cv_input_frames = {"frame_1": image}
    panel.industrial_cv_plan = {
        "schema_version": "industrial-cv-plan.v1",
        "cv_mode": "industrial",
        "plan_id": "industrial_missing_status_ui",
        "actions": [
            {
                "action_id": "action_measure",
                "action_type": "measure_component",
                "source_ref": "frame_1",
                "steps": [
                    {
                        "id": "threshold",
                        "step_type": "threshold_mask",
                        "params": {"method": "fixed", "threshold": 100},
                    },
                    {
                        "id": "components",
                        "step_type": "connected_components",
                        "params": {"area_min": 10},
                    },
                    {"id": "emit", "step_type": "emit_result"},
                ],
            }
        ],
    }
    warnings = []
    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda parent, title, message: warnings.append((parent, title, message)),
    )

    _configure_layout_panel(panel)
    panel.industrial_cv_run_id = "run_industrial_missing_status"
    latest_run = _run_industrial_plan(panel)
    store = IndustrialCvRunStore.at(
        panel.industrial_cv_store_root,
        session_id=panel.industrial_cv_session_id,
    )
    run_path = store.layout.root / "runs" / latest_run["run_id"] / "run.json"
    run_payload = json.loads(run_path.read_text(encoding="utf-8"))
    run_payload.pop("status", None)
    run_path.write_text(
        json.dumps(run_payload, ensure_ascii=True, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    assert warnings == []

    panel.industrial_cv_plan = {
        "schema_version": "industrial-cv-plan.v1",
        "cv_mode": "industrial",
        "plan_id": "stale_plan",
        "actions": [],
    }
    panel.industrial_cv_run = {"run_id": "stale_run", "plan_id": "stale_plan"}
    panel.industrial_cv_run_result = object()
    panel.industrial_cv_stored_run = {"run_ref": "runs/stale/run.json"}
    panel.industrial_cv_markup_refs = {"run_id": "stale_run", "plan_id": "stale_plan"}
    panel.industrial_cv_markup_refs_ref = "runs/stale/artifacts/markup_refs.json"
    panel.industrial_cv_review_decision = {"run_id": "stale_run"}
    panel.industrial_cv_export_manifest = {"run_id": "stale_run"}
    panel.industrial_cv_collection_manifest = {"samples": [{"run_id": "stale_run"}]}
    panel.industrial_cv_persistence_diagnostics = []

    loaded = _load_latest_industrial_run(panel)
    snapshot = panel.industrial_cv_workspace.refresh_from_panel()

    assert loaded == {}
    assert len(warnings) == 1
    assert warnings[0][1] == "Load latest Industrial run failed"
    assert "missing status" in warnings[0][2]
    assert panel.industrial_cv_run == {}
    assert panel.industrial_cv_plan == {}
    assert panel.industrial_cv_run_result is None
    assert panel.industrial_cv_stored_run == {}
    assert panel.industrial_cv_markup_refs == {}
    assert panel.industrial_cv_markup_refs_ref == ""
    assert panel.industrial_cv_review_decision == {}
    assert panel.industrial_cv_export_manifest == {}
    assert panel.industrial_cv_collection_manifest == {}
    assert snapshot["run"]["available"] is False
    assert snapshot["plan"]["available"] is False
    diagnostic = snapshot["diagnostics"]["rows"][0]
    assert diagnostic["code"] == "load_latest_artifact_invalid"
    assert diagnostic["diagnostic_source"] == "load_latest"
    assert diagnostic["required"]["artifact"] == (
        "valid Industrial latest-run JSON artifacts"
    )
    assert "missing status" in diagnostic["found"]["error"]
    diagnostics_panel = panel.industrial_cv_workspace.diagnostics_panel
    assert diagnostics_panel.table.rowCount() == 1
    assert diagnostics_panel.current_diagnostic()["code"] == (
        "load_latest_artifact_invalid"
    )
    assert "missing status" in diagnostics_panel.details_view.toPlainText()


def test_industrial_workspace_load_latest_run_plan_artifact_mismatch_is_visible(
    monkeypatch,
    tmp_path,
):
    from screen_selector.cv.industrial.store import IndustrialCvRunStore

    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )

    image = np.zeros((64, 96, 3), dtype=np.uint8)
    cv2.rectangle(image, (12, 10), (42, 34), (255, 255, 255), -1)
    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "industrial"})},
    )()
    panel.industrial_cv_store_root = tmp_path / "industrial_cv_store"
    panel.industrial_cv_session_id = "session_industrial_plan_mismatch_ui"
    panel.industrial_cv_input_frames = {"frame_1": image}
    panel.industrial_cv_plan = {
        "schema_version": "industrial-cv-plan.v1",
        "cv_mode": "industrial",
        "plan_id": "industrial_plan_mismatch_ui",
        "actions": [
            {
                "action_id": "action_measure",
                "action_type": "measure_component",
                "source_ref": "frame_1",
                "steps": [
                    {
                        "id": "threshold",
                        "step_type": "threshold_mask",
                        "params": {"method": "fixed", "threshold": 100},
                    },
                    {
                        "id": "components",
                        "step_type": "connected_components",
                        "params": {"area_min": 10},
                    },
                    {"id": "emit", "step_type": "emit_result"},
                ],
            }
        ],
    }
    warnings = []
    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda parent, title, message: warnings.append((parent, title, message)),
    )

    _configure_layout_panel(panel)
    panel.industrial_cv_run_id = "run_industrial_plan_mismatch"
    latest_run = _run_industrial_plan(panel)
    stored = dict(panel.industrial_cv_stored_run)
    store = IndustrialCvRunStore.at(
        panel.industrial_cv_store_root,
        session_id=panel.industrial_cv_session_id,
    )
    plan_path = store.layout.root / stored["plan_ref"]
    wrong_plan_id = "industrial_plan_mismatch_other"
    plan_payload = json.loads(plan_path.read_text(encoding="utf-8"))
    plan_payload["plan_id"] = wrong_plan_id
    plan_path.write_text(
        json.dumps(plan_payload, ensure_ascii=True, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    assert warnings == []

    panel.industrial_cv_plan = {
        "schema_version": "industrial-cv-plan.v1",
        "cv_mode": "industrial",
        "plan_id": "stale_plan",
        "actions": [],
    }
    panel.industrial_cv_run = {"run_id": "stale_run", "plan_id": "stale_plan"}
    panel.industrial_cv_run_result = object()
    panel.industrial_cv_stored_run = {"run_ref": "runs/stale/run.json"}
    panel.industrial_cv_markup_refs = {"run_id": "stale_run", "plan_id": "stale_plan"}
    panel.industrial_cv_markup_refs_ref = "runs/stale/artifacts/markup_refs.json"
    panel.industrial_cv_review_decision = {"run_id": "stale_run"}
    panel.industrial_cv_export_manifest = {"run_id": "stale_run"}
    panel.industrial_cv_collection_manifest = {"samples": [{"run_id": "stale_run"}]}
    panel.industrial_cv_persistence_diagnostics = []

    loaded = _load_latest_industrial_run(panel)
    snapshot = panel.industrial_cv_workspace.refresh_from_panel()

    assert loaded == {}
    assert len(warnings) == 1
    assert warnings[0][1] == "Load latest Industrial run failed"
    assert "plan artifact mismatch" in warnings[0][2]
    assert latest_run["plan_id"] in warnings[0][2]
    assert wrong_plan_id in warnings[0][2]
    assert panel.industrial_cv_run == {}
    assert panel.industrial_cv_plan == {}
    assert panel.industrial_cv_run_result is None
    assert panel.industrial_cv_stored_run == {}
    assert panel.industrial_cv_markup_refs == {}
    assert panel.industrial_cv_markup_refs_ref == ""
    assert panel.industrial_cv_review_decision == {}
    assert panel.industrial_cv_export_manifest == {}
    assert panel.industrial_cv_collection_manifest == {}
    assert snapshot["run"]["available"] is False
    assert snapshot["plan"]["available"] is False
    diagnostic = snapshot["diagnostics"]["rows"][0]
    assert diagnostic["code"] == "load_latest_manifest_mismatch"
    assert diagnostic["diagnostic_source"] == "load_latest"
    assert diagnostic["required"]["plan_artifact"] == (
        "same plan_id as the latest Industrial run"
    )
    assert "plan artifact mismatch" in diagnostic["found"]["error"]
    assert latest_run["plan_id"] in diagnostic["found"]["error"]
    assert wrong_plan_id in diagnostic["found"]["error"]
    assert "Repair or regenerate" in diagnostic["safe_action"]
    diagnostics_panel = panel.industrial_cv_workspace.diagnostics_panel
    assert diagnostics_panel.table.rowCount() == 1
    assert diagnostics_panel.current_diagnostic()["code"] == (
        "load_latest_manifest_mismatch"
    )
    assert "plan artifact mismatch" in diagnostics_panel.details_view.toPlainText()


def test_industrial_workspace_load_latest_run_plan_schema_invalid_is_visible(
    monkeypatch,
    tmp_path,
):
    from screen_selector.cv.industrial.store import IndustrialCvRunStore

    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )

    image = np.zeros((64, 96, 3), dtype=np.uint8)
    cv2.rectangle(image, (12, 10), (42, 34), (255, 255, 255), -1)
    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "industrial"})},
    )()
    panel.industrial_cv_store_root = tmp_path / "industrial_cv_store"
    panel.industrial_cv_session_id = "session_industrial_plan_schema_ui"
    panel.industrial_cv_input_frames = {"frame_1": image}
    panel.industrial_cv_plan = {
        "schema_version": "industrial-cv-plan.v1",
        "cv_mode": "industrial",
        "plan_id": "industrial_plan_schema_ui",
        "actions": [
            {
                "action_id": "action_measure",
                "action_type": "measure_component",
                "source_ref": "frame_1",
                "steps": [
                    {
                        "id": "threshold",
                        "step_type": "threshold_mask",
                        "params": {"method": "fixed", "threshold": 100},
                    },
                    {
                        "id": "components",
                        "step_type": "connected_components",
                        "params": {"area_min": 10},
                    },
                    {"id": "emit", "step_type": "emit_result"},
                ],
            }
        ],
    }
    warnings = []
    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda parent, title, message: warnings.append((parent, title, message)),
    )

    _configure_layout_panel(panel)
    panel.industrial_cv_run_id = "run_industrial_plan_schema"
    latest_run = _run_industrial_plan(panel)
    stored = dict(panel.industrial_cv_stored_run)
    store = IndustrialCvRunStore.at(
        panel.industrial_cv_store_root,
        session_id=panel.industrial_cv_session_id,
    )
    plan_path = store.layout.root / stored["plan_ref"]
    bad_schema = "industrial-cv-plan.v0"
    plan_payload = json.loads(plan_path.read_text(encoding="utf-8"))
    plan_payload["schema_version"] = bad_schema
    plan_path.write_text(
        json.dumps(plan_payload, ensure_ascii=True, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    assert warnings == []

    panel.industrial_cv_plan = {
        "schema_version": "industrial-cv-plan.v1",
        "cv_mode": "industrial",
        "plan_id": "stale_plan",
        "actions": [],
    }
    panel.industrial_cv_run = {"run_id": "stale_run", "plan_id": "stale_plan"}
    panel.industrial_cv_run_result = object()
    panel.industrial_cv_stored_run = {"run_ref": "runs/stale/run.json"}
    panel.industrial_cv_markup_refs = {"run_id": "stale_run", "plan_id": "stale_plan"}
    panel.industrial_cv_markup_refs_ref = "runs/stale/artifacts/markup_refs.json"
    panel.industrial_cv_review_decision = {"run_id": "stale_run"}
    panel.industrial_cv_export_manifest = {"run_id": "stale_run"}
    panel.industrial_cv_collection_manifest = {"samples": [{"run_id": "stale_run"}]}
    panel.industrial_cv_persistence_diagnostics = []

    loaded = _load_latest_industrial_run(panel)
    snapshot = panel.industrial_cv_workspace.refresh_from_panel()

    assert loaded == {}
    assert len(warnings) == 1
    assert warnings[0][1] == "Load latest Industrial run failed"
    assert "unsupported schema_version" in warnings[0][2]
    assert bad_schema in warnings[0][2]
    assert panel.industrial_cv_run == {}
    assert panel.industrial_cv_plan == {}
    assert panel.industrial_cv_run_result is None
    assert panel.industrial_cv_stored_run == {}
    assert panel.industrial_cv_markup_refs == {}
    assert panel.industrial_cv_markup_refs_ref == ""
    assert panel.industrial_cv_review_decision == {}
    assert panel.industrial_cv_export_manifest == {}
    assert panel.industrial_cv_collection_manifest == {}
    assert snapshot["run"]["available"] is False
    assert snapshot["plan"]["available"] is False
    diagnostic = snapshot["diagnostics"]["rows"][0]
    assert diagnostic["code"] == "load_latest_artifact_invalid"
    assert diagnostic["diagnostic_source"] == "load_latest"
    assert diagnostic["required"]["artifact"] == (
        "valid Industrial latest-run JSON artifacts"
    )
    assert "unsupported schema_version" in diagnostic["found"]["error"]
    assert bad_schema in diagnostic["found"]["error"]
    diagnostics_panel = panel.industrial_cv_workspace.diagnostics_panel
    assert diagnostics_panel.table.rowCount() == 1
    assert diagnostics_panel.current_diagnostic()["code"] == (
        "load_latest_artifact_invalid"
    )
    assert "unsupported schema_version" in diagnostics_panel.details_view.toPlainText()


def test_configure_cv_panel_layout_shows_uav_source_preflight_summary(monkeypatch):
    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )

    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "uav"})},
    )()
    panel.uav_cv_plan = {
        "schema_version": "uav-cv-plan.v1",
        "cv_mode": "uav",
        "plan_id": "uav_plan_ui",
        "mission_id": "mission_ui",
        "source_bundle": {
            "schema_version": "uav-source-bundle.v1",
            "source_id": "uav_source_ui",
            "source_kind": "frame_sequence",
            "media_refs": ["frame_0001", "frame_0002"],
        },
        "actions": [{"action_id": "ua_1"}],
    }
    panel.uav_cv_source_import = {
        "source_bundle": panel.uav_cv_plan["source_bundle"],
        "source_refs": ["frame_0001", "frame_0002"],
        "diagnostics": [],
    }
    panel.uav_cv_telemetry_bundle = {
        "schema_version": "uav-telemetry-bundle.v1",
        "telemetry_id": "telemetry_ui",
        "source_ref": "telemetry/flight.jsonl",
        "sample_count": 2,
        "time_range_ms": [1000, 2500],
        "samples": [
            {
                "timestamp_ms": 1000,
                "position": {"lat": 50.0, "lon": 8.0, "alt_m": 120.0},
                "attitude": {"roll_deg": 0.0, "pitch_deg": -3.0, "yaw_deg": 12.0},
            },
            {
                "timestamp_ms": 2500,
                "position": {"lat": 50.1, "lon": 8.1, "alt_m": 121.0},
                "attitude": {"roll_deg": 0.1, "pitch_deg": -2.5, "yaw_deg": 13.0},
            },
        ],
    }
    panel.uav_cv_calibration_bundle = {
        "schema_version": "uav-camera-calibration.v1",
        "calibration_id": "calibration_ui",
        "camera_model": "opencv_pinhole",
        "image_size": {"width": 4000, "height": 3000},
        "intrinsics": {"fx": 1200.5, "fy": 1199.25, "cx": 1999.5, "cy": 1500.25},
        "distortion": {"model": "radtan", "coeffs": [0.1, -0.01]},
        "valid_for_source_kinds": ["frame_sequence"],
    }
    panel.uav_cv_preflight_report = {
        "status": "blocked",
        "diagnostics": [
            {"code": "frame_time_missing", "severity": "error"},
            {"code": "geo_transform_missing", "severity": "error"},
        ],
    }
    panel.uav_cv_run = {
        "schema_version": "uav-cv-run.v1",
        "run_id": "uav_run_ui",
        "status": "blocked",
        "artifact_refs": {
            "source_bundle": "../../sources/uav_source_ui.json",
            "source_inputs": "../../inputs/uav_run_ui_source_inputs.jsonl",
            "telemetry": "../../telemetry/uav_run_ui_telemetry.json",
            "calibration": "../../calibration/uav_run_ui_calibration.json",
            "frame_index": "frame_index.jsonl",
            "detections": "artifacts/detections.jsonl",
            "tracks": "artifacts/tracks.jsonl",
            "geo_observations": "artifacts/geo_observations.jsonl",
            "quality_metrics": "artifacts/quality_metrics.jsonl",
            "report": "artifacts/report.json",
        },
        "diagnostics": [{"code": "frame_time_missing"}],
        "outputs": {
            "uav_action_ui": {
                "data": {
                    "uav": {
                        "detections": [{"detection_id": "det_ui"}],
                        "tracks": [{"track_id": "track_ui"}],
                        "geo_observations": [{"observation_id": "geo_ui"}],
                        "quality": [{"code": "geo_precision_low", "passed": False}],
                    },
                },
            },
        },
    }
    panel.uav_cv_review_draft = {
        "schema_version": "uav-cv-review-decision.v2",
        "decision_id": "uav_review_ui",
        "decision": "needs_changes",
        "target_ref": "uav_run_ui",
    }
    panel.uav_cv_export_draft = {
        "schema_version": "uav-cv-export-manifest.v1",
        "run_id": "uav_run_ui",
        "artifacts": [{"artifact_key": "geojson"}],
        "review_required": True,
    }

    _configure_layout_panel(panel)
    snapshot = panel.uav_cv_workspace.refresh_from_panel()

    assert panel.uav_cv_workspace.isHidden() is False
    assert isinstance(panel.uav_cv_workspace.workspace_tabs, QTabWidget)
    assert panel.uav_cv_workspace.workspace_tabs.count() == 4
    assert all(
        isinstance(panel.uav_cv_workspace.workspace_tabs.widget(index), QScrollArea)
        for index in range(panel.uav_cv_workspace.workspace_tabs.count())
    )
    assert panel.uav_cv_workspace.plan_label.parentWidget() is panel.uav_cv_workspace.source_page_content
    assert panel.uav_cv_workspace.plan_dry_run_label.parentWidget() is panel.uav_cv_workspace.preview_page_content
    assert panel.uav_cv_workspace.review_label.parentWidget() is panel.uav_cv_workspace.apply_page_content
    assert panel.uav_cv_workspace.evidence_label.parentWidget() is panel.uav_cv_workspace.evidence_page_content
    assert all(
        button.maximumWidth() == MODE_WORKSPACE_ACTION_MAX_WIDTH
        for button in (
            panel.uav_cv_workspace.import_source_file_btn,
            panel.uav_cv_workspace.import_source_folder_btn,
            panel.uav_cv_workspace.import_telemetry_btn,
            panel.uav_cv_workspace.import_calibration_btn,
            panel.uav_cv_workspace.preflight_btn,
            panel.uav_cv_workspace.run_plan_btn,
            panel.uav_cv_workspace.load_latest_run_btn,
            panel.uav_cv_workspace.explain_markup_links_btn,
            panel.uav_cv_workspace.prepare_review_draft_btn,
            panel.uav_cv_workspace.apply_review_draft_btn,
            panel.uav_cv_workspace.prepare_promotion_patch_btn,
            panel.uav_cv_workspace.apply_promotion_patch_btn,
            panel.uav_cv_workspace.prepare_export_draft_btn,
            panel.uav_cv_workspace.apply_export_draft_btn,
        )
    )
    assert snapshot["plan"]["plan_id"] == "uav_plan_ui"
    assert snapshot["source"]["source_id"] == "uav_source_ui"
    assert snapshot["source"]["frame_count"] == 2
    assert snapshot["telemetry"]["telemetry_id"] == "telemetry_ui"
    assert snapshot["telemetry"]["sample_count"] == 2
    assert snapshot["calibration"]["calibration_id"] == "calibration_ui"
    assert snapshot["calibration"]["image_width"] == 4000
    assert snapshot["preflight"]["status"] == "blocked"
    assert snapshot["preflight"]["errors"] == 2
    assert snapshot["run"]["status"] == "blocked"
    assert snapshot["run"]["artifact_ref_count"] == 10
    assert snapshot["run"]["detection_count"] == 1
    assert snapshot["run"]["track_count"] == 1
    assert snapshot["run"]["geo_observation_count"] == 1
    assert snapshot["run"]["quality_count"] == 1
    assert snapshot["run"]["quality_failed"] == 1
    assert snapshot["run"]["quality_codes"] == ["geo_precision_low"]
    assert snapshot["evidence"]["artifact_ref_count"] == 10
    assert snapshot["evidence"]["telemetry_ref"] == "../../telemetry/uav_run_ui_telemetry.json"
    assert snapshot["evidence"]["calibration_ref"] == "../../calibration/uav_run_ui_calibration.json"
    assert snapshot["evidence"]["report_ref"] == "artifacts/report.json"
    assert snapshot["evidence"]["has_detections"] is True
    assert snapshot["evidence"]["has_tracks"] is True
    assert snapshot["evidence"]["has_geo_observations"] is True
    assert snapshot["evidence"]["has_quality_metrics"] is True
    assert snapshot["review_draft"]["decision"] == "needs_changes"
    assert snapshot["review_draft"]["state"] == "needs_changes"
    assert snapshot["export_draft"]["artifacts"] == 1
    assert snapshot["export_draft"]["state"] == "draft"
    assert snapshot["workflow"]["workflow_ready"] is False
    assert snapshot["workflow"]["blocked_reason"] == "uav_core_workflow_not_ready"
    assert "uav_source_ui" in panel.uav_cv_workspace.source_label.text()
    assert "telemetry_ui" in panel.uav_cv_workspace.telemetry_label.text()
    assert "calibration_ui" in panel.uav_cv_workspace.calibration_label.text()
    assert "blocked" in panel.uav_cv_workspace.preflight_label.text()
    assert "evidence=10" in panel.uav_cv_workspace.run_label.text()
    assert "detections=1" in panel.uav_cv_workspace.run_label.text()
    assert "tracks=1" in panel.uav_cv_workspace.run_label.text()
    assert "geo=1" in panel.uav_cv_workspace.run_label.text()
    assert "quality=1" in panel.uav_cv_workspace.run_label.text()
    assert "failed=1" in panel.uav_cv_workspace.run_label.text()
    assert "artifacts=10" in panel.uav_cv_workspace.evidence_label.text()
    assert "telemetry=yes" in panel.uav_cv_workspace.evidence_label.text()
    assert "detections=yes" in panel.uav_cv_workspace.evidence_label.text()
    assert "tracks=yes" in panel.uav_cv_workspace.evidence_label.text()
    assert "geo=yes" in panel.uav_cv_workspace.evidence_label.text()
    assert "quality=yes" in panel.uav_cv_workspace.evidence_label.text()
    assert "needs_changes" in panel.uav_cv_workspace.review_label.text()
    assert "uav_core_workflow_not_ready" in panel.uav_cv_workspace.export_label.text()
    assert panel.uav_cv_workspace.prepare_review_draft_btn.isEnabled() is True
    assert panel.uav_cv_workspace.apply_review_draft_btn.isEnabled() is True
    assert panel.uav_cv_workspace.prepare_promotion_patch_btn.isEnabled() is True
    assert panel.uav_cv_workspace.apply_promotion_patch_btn.isEnabled() is True
    assert panel.uav_cv_workspace.prepare_export_draft_btn.isEnabled() is False
    assert panel.uav_cv_workspace.apply_export_draft_btn.isEnabled() is False
    diagnostics_text = panel.uav_cv_workspace.diagnostics_view.toPlainText()
    assert "preflight: error frame_time_missing" in diagnostics_text
    assert "preflight: error geo_transform_missing" in diagnostics_text
    assert "run: info frame_time_missing" in diagnostics_text


def test_uav_workspace_run_preflight_updates_panel_report(monkeypatch):
    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )

    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "uav"})},
    )()
    panel.uav_cv_plan = {
        "schema_version": "uav-cv-plan.v1",
        "cv_mode": "uav",
        "plan_id": "uav_preflight_ui",
        "mission_id": "mission_preflight_ui",
        "source_bundle": {
            "schema_version": "uav-source-bundle.v1",
            "source_id": "uav_preflight_source",
            "source_kind": "frame_sequence",
            "media_refs": ["frame_0001", "frame_0002"],
            "frame_index_ref": "inline:frame_index",
        },
        "actions": [
            {
                "action_id": "action_similarity",
                "action_type": "quality_similarity",
                "source_ref": "frame_0002",
                "steps": [
                    {"id": "sample", "step_type": "sample_video_frames"},
                    {"id": "similarity", "step_type": "compute_frame_similarity"},
                ],
            }
        ],
    }
    panel.uav_cv_input_bundle = UavInputBundle.from_frames(
        {
            "frame_0001": np.zeros((8, 8, 3), dtype=np.uint8),
            "frame_0002": np.zeros((8, 8, 3), dtype=np.uint8),
        },
        timestamps_ms={"frame_0001": 1000.0, "frame_0002": 1250.0},
    )

    _configure_layout_panel(panel)
    assert callable(panel.get_current_uav_inputs)
    assert callable(panel.run_uav_preflight)
    assert panel.get_current_uav_inputs() is panel.uav_cv_input_bundle

    report = panel.uav_cv_workspace.run_preflight_from_panel()

    assert report["status"] == "ok"
    assert panel.uav_cv_preflight_report["status"] == "ok"
    assert panel.uav_cv_preflight_outcome["status"] == "preview"
    assert panel.uav_cv_workspace.preflight_btn.isEnabled() is True
    assert "status=ok" in panel.uav_cv_workspace.preflight_label.text()


def test_uav_workspace_explains_markup_links_without_geometry(monkeypatch):
    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )

    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "uav"})},
    )()
    panel.uav_cv_plan = {
        "schema_version": "uav-cv-plan.v1",
        "cv_mode": "uav",
        "plan_id": "uav_markup_links_ui",
        "mission_id": "mission_markup_links_ui",
        "source_bundle": {
            "schema_version": "uav-source-bundle.v1",
            "source_id": "source_markup_links_ui",
            "source_kind": "frame_sequence",
            "media_refs": ["frame_0001"],
            "frame_index_ref": "inline:frame_index",
        },
        "actions": [],
    }
    panel.uav_cv_run = {
        "schema_version": "uav-cv-run.v1",
        "run_id": "run_markup_links_ui",
        "plan_id": "uav_markup_links_ui",
        "status": "completed",
        "artifact_refs": {"detections": "artifacts/detections.jsonl"},
        "outputs": {
            "mission_markup_links_ui": {
                "data": {
                    "uav": {
                        "detections": [
                            {
                                "detection_id": "det_ui_1",
                                "class_label": "vehicle",
                                "confidence": 0.91,
                                "bbox": {
                                    "x": 1,
                                    "y": 2,
                                    "width": 3,
                                    "height": 4,
                                },
                                "frame_id": "frame_0001",
                            }
                        ]
                    }
                }
            }
        },
    }
    warnings = []
    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda parent, title, message: warnings.append((parent, title, message)),
    )

    _configure_layout_panel(panel)
    result = panel.uav_cv_workspace.explain_markup_links_from_panel()
    snapshot = panel.uav_cv_workspace.refresh_from_panel()
    artifact_text = panel.uav_cv_workspace.artifact_refs_view.toPlainText()

    assert result["candidate_count"] == 1
    assert result["by_evidence_kind"]["detection"] == 1
    assert panel.uav_cv_markup_links == result
    assert panel.uav_cv_markup_links_outcome["status"] == "preview"
    assert snapshot["markup_links"]["candidate_count"] == 1
    assert "candidates=1" in panel.uav_cv_workspace.markup_links_label.text()
    assert "detections=1" in panel.uav_cv_workspace.markup_links_label.text()
    assert "det_ui_1" in artifact_text
    assert "bbox" not in artifact_text
    assert "geometry" not in artifact_text
    assert warnings == []


def test_uav_workspace_review_draft_targets_single_markup_candidate(monkeypatch):
    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )
    _enable_uav_full_workflow_for_legacy_test(monkeypatch)

    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "uav"})},
    )()
    panel.uav_cv_plan = {
        "schema_version": "uav-cv-plan.v1",
        "cv_mode": "uav",
        "plan_id": "uav_markup_review_ui",
        "mission_id": "mission_markup_review_ui",
        "source_bundle": {
            "schema_version": "uav-source-bundle.v1",
            "source_id": "source_markup_review_ui",
            "source_kind": "frame_sequence",
            "media_refs": ["frame_0001"],
            "frame_index_ref": "inline:frame_index",
        },
        "actions": [],
    }
    panel.uav_cv_run = {
        "schema_version": "uav-cv-run.v1",
        "run_id": "run_markup_review_ui",
        "plan_id": "uav_markup_review_ui",
        "status": "completed",
        "artifact_refs": {
            "detections": "artifacts/detections.jsonl",
            "markup_refs": "artifacts/markup_refs.json",
        },
        "outputs": {
            "mission_markup_review_ui": {
                "data": {
                    "uav": {
                        "detections": [
                            {
                                "detection_id": "det_review_ui_1",
                                "class_label": "vehicle",
                                "bbox": {
                                    "x": 1,
                                    "y": 2,
                                    "width": 3,
                                    "height": 4,
                                },
                                "frame_id": "frame_0001",
                            }
                        ]
                    }
                }
            }
        },
    }

    _configure_layout_panel(panel)
    links = panel.uav_cv_workspace.explain_markup_links_from_panel()
    draft = panel.uav_cv_workspace.prepare_review_draft_from_panel()
    snapshot = panel.uav_cv_workspace.refresh_from_panel()

    candidate_id = links["links"][0]["markup_candidate_id"]
    assert panel.uav_cv_workspace.markup_candidate_combo.currentData() == candidate_id
    assert draft["markup_candidate_id"] == candidate_id
    assert draft["target_ref"] == ""
    assert draft["artifact_ref"] == "artifacts/detections.jsonl"
    assert panel.uav_cv_review_draft_outcome["status"] == "preview"
    assert snapshot["review_draft"]["markup_candidate_id"] == candidate_id
    assert candidate_id in panel.uav_cv_workspace.review_label.text()


def test_uav_workspace_apply_review_draft_rejects_stale_markup_candidate(monkeypatch):
    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )
    _enable_uav_full_workflow_for_legacy_test(monkeypatch)

    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "uav"})},
    )()
    panel.uav_cv_store_root = "unused_store_root"
    panel.uav_cv_plan = {
        "schema_version": "uav-cv-plan.v1",
        "cv_mode": "uav",
        "plan_id": "uav_review_apply_validation_ui",
        "mission_id": "mission_review_apply_validation_ui",
        "source_bundle": {
            "schema_version": "uav-source-bundle.v1",
            "source_id": "source_review_apply_validation_ui",
            "source_kind": "frame_sequence",
            "media_refs": ["frame_0001"],
            "frame_index_ref": "inline:frame_index",
        },
        "actions": [],
    }
    panel.uav_cv_run = {
        "schema_version": "uav-cv-run.v1",
        "run_id": "run_review_apply_validation_ui",
        "plan_id": "uav_review_apply_validation_ui",
        "status": "completed",
        "artifact_refs": {
            "detections": "artifacts/detections.jsonl",
            "markup_refs": "artifacts/markup_refs.json",
        },
        "outputs": {
            "mission_review_apply_validation_ui": {
                "data": {
                    "uav": {
                        "detections": [
                            {
                                "detection_id": "det_apply_validation_1",
                                "class_label": "vehicle",
                                "bbox": {
                                    "x": 1,
                                    "y": 2,
                                    "width": 3,
                                    "height": 4,
                                },
                                "frame_id": "frame_0001",
                            }
                        ]
                    }
                }
            }
        },
    }
    warnings = []
    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda parent, title, message: warnings.append((parent, title, message)),
    )

    _configure_layout_panel(panel)
    panel.uav_cv_workspace.explain_markup_links_from_panel()
    draft = panel.uav_cv_workspace.prepare_review_draft_from_panel()
    stale_draft = dict(draft)
    stale_draft["markup_candidate_id"] = (
        "uav:run_review_apply_validation_ui:mission_review_apply_validation_ui:"
        "detection:missing"
    )
    panel.uav_cv_review_draft = stale_draft
    applied = panel.uav_cv_workspace.apply_review_draft_from_panel()

    assert applied == {}
    assert len(warnings) == 1
    assert "markup_candidate" in warnings[0][2]


def test_uav_workspace_review_draft_requires_selected_markup_candidate(monkeypatch):
    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )
    _enable_uav_full_workflow_for_legacy_test(monkeypatch)

    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "uav"})},
    )()
    panel.uav_cv_plan = {
        "schema_version": "uav-cv-plan.v1",
        "cv_mode": "uav",
        "plan_id": "uav_markup_review_multi_ui",
        "mission_id": "mission_markup_review_multi_ui",
        "source_bundle": {
            "schema_version": "uav-source-bundle.v1",
            "source_id": "source_markup_review_multi_ui",
            "source_kind": "frame_sequence",
            "media_refs": ["frame_0001"],
            "frame_index_ref": "inline:frame_index",
        },
        "actions": [],
    }
    panel.uav_cv_run = {
        "schema_version": "uav-cv-run.v1",
        "run_id": "run_markup_review_multi_ui",
        "plan_id": "uav_markup_review_multi_ui",
        "status": "completed",
        "artifact_refs": {
            "detections": "artifacts/detections.jsonl",
            "markup_refs": "artifacts/markup_refs.json",
        },
        "outputs": {
            "mission_markup_review_multi_ui": {
                "data": {
                    "uav": {
                        "detections": [
                            {
                                "detection_id": "det_review_multi_1",
                                "class_label": "vehicle",
                                "bbox": {
                                    "x": 1,
                                    "y": 2,
                                    "width": 3,
                                    "height": 4,
                                },
                                "frame_id": "frame_0001",
                            },
                            {
                                "detection_id": "det_review_multi_2",
                                "class_label": "building",
                                "bbox": {
                                    "x": 5,
                                    "y": 6,
                                    "width": 7,
                                    "height": 8,
                                },
                                "frame_id": "frame_0001",
                            },
                        ]
                    }
                }
            }
        },
    }
    warnings = []
    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda parent, title, message: warnings.append((parent, title, message)),
    )

    _configure_layout_panel(panel)
    links = panel.uav_cv_workspace.explain_markup_links_from_panel()
    ambiguous_draft = panel.uav_cv_workspace.prepare_review_draft_from_panel()

    assert links["candidate_count"] == 2
    assert ambiguous_draft == {}
    assert not hasattr(panel, "uav_cv_review_draft")
    assert len(warnings) == 1
    assert "Multiple UAV markup candidates" in warnings[0][2]
    assert panel.uav_cv_workspace.markup_candidate_combo.count() == 3
    assert panel.uav_cv_workspace.markup_candidate_combo.currentData() == ""

    selected_candidate_id = links["links"][1]["markup_candidate_id"]
    panel.uav_cv_workspace.markup_candidate_combo.setCurrentIndex(2)
    assert panel.uav_cv_selected_markup_candidate_id == selected_candidate_id
    selected_draft = panel.uav_cv_workspace.prepare_review_draft_from_panel()

    assert selected_draft["markup_candidate_id"] == selected_candidate_id
    assert selected_draft["target_ref"] == ""
    assert selected_draft["artifact_ref"] == "artifacts/detections.jsonl"


def test_uav_workspace_preflight_error_is_visible_to_user(monkeypatch):
    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )

    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "uav"})},
    )()
    panel.run_uav_preflight = lambda: (_ for _ in ()).throw(RuntimeError("preflight boom"))
    warnings = []

    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda parent, title, message: warnings.append((parent, title, message)),
    )

    _configure_layout_panel(panel)
    report = panel.uav_cv_workspace.run_preflight_from_panel()

    assert report == {}
    assert len(warnings) == 1
    assert warnings[0][1] == "UAV preflight failed"
    assert "preflight boom" in warnings[0][2]


def test_uav_workspace_import_source_spec_updates_current_inputs_and_preflight(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )

    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "uav"})},
    )()
    panel.uav_cv_preflight_report = {"status": "stale", "diagnostics": []}
    panel.uav_cv_run = {
        "schema_version": "uav-cv-run.v1",
        "run_id": "stale_run",
        "status": "completed",
        "artifact_refs": {"report": "artifacts/stale_report.json"},
    }
    panel.uav_cv_stored_run = {"run_ref": "runs/stale/run.json"}

    _configure_layout_panel(panel)
    assert callable(panel.import_uav_source_spec)
    assert callable(panel.apply_uav_source_import)

    image_path = tmp_path / "frame_0001.png"
    ok = cv2.imwrite(str(image_path), np.zeros((8, 8, 3), dtype=np.uint8))
    assert ok

    result = panel.import_uav_source_spec(
        {
            "source_kind": "image_file",
            "path": str(image_path),
            "source_id": "imported_source",
            "source_ref": "frame_0001",
            "timestamp_ms": 1000.0,
        }
    )

    assert result.source_bundle.source_id == "imported_source"
    assert panel.uav_cv_source_import is result
    assert panel.uav_cv_source_bundle is result.source_bundle
    assert panel.uav_cv_input_bundle is result.inputs
    assert panel.get_current_uav_inputs() is result.inputs
    assert panel.uav_cv_preflight_report is None
    assert panel.uav_cv_run is None
    assert panel.uav_cv_stored_run is None
    assert panel.uav_cv_workspace.refresh_from_panel()["run"]["available"] is False

    panel.uav_cv_plan = {
        "schema_version": "uav-cv-plan.v1",
        "cv_mode": "uav",
        "plan_id": "uav_import_preflight",
        "mission_id": "mission_import_preflight",
        "source_bundle": result.source_bundle.to_dict(),
        "actions": [
            {
                "action_id": "action_detect",
                "action_type": "detection",
                "source_ref": "frame_0001",
                "steps": [{"id": "detect", "step_type": "detect_objects"}],
            }
        ],
    }

    report = panel.run_uav_preflight()
    snapshot = panel.uav_cv_workspace.refresh_from_panel()

    assert report["status"] == "ok"
    assert panel.uav_cv_preflight_report["status"] == "ok"
    assert snapshot["source"]["source_id"] == "imported_source"
    assert snapshot["source"]["frame_count"] == 1
    assert "status=ok" in panel.uav_cv_workspace.preflight_label.text()


def test_uav_workspace_import_telemetry_and_calibration_files(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )

    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "uav"})},
    )()
    panel.uav_cv_preflight_report = {"status": "stale", "diagnostics": []}

    _configure_layout_panel(panel)
    assert callable(panel.import_uav_telemetry_file)
    assert callable(panel.import_uav_calibration_file)

    telemetry_path = tmp_path / "telemetry.csv"
    with telemetry_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["timestamp_ms", "lat", "lon", "altitude_m", "yaw", "pitch", "roll"],
        )
        writer.writeheader()
        writer.writerows(
            [
                {
                    "timestamp_ms": 1000,
                    "lat": 50.123456,
                    "lon": 8.654321,
                    "altitude_m": 123.4,
                    "yaw": 12.5,
                    "pitch": -3.25,
                    "roll": 0.75,
                },
                {
                    "timestamp_ms": 1250,
                    "lat": 50.123457,
                    "lon": 8.654322,
                    "altitude_m": 123.8,
                    "yaw": 12.75,
                    "pitch": -3.0,
                    "roll": 0.5,
                },
            ]
        )
    calibration_path = tmp_path / "camera_calibration.json"
    calibration_path.write_text(
        json.dumps(
            {
                "calibration_id": "drone_cam_v1",
                "camera_model": "opencv_pinhole",
                "image_size": {"width": 4000, "height": 3000},
                "intrinsics": {
                    "fx": 1200.5,
                    "fy": 1199.25,
                    "cx": 1999.5,
                    "cy": 1500.25,
                },
                "distortion": {
                    "model": "radtan",
                    "coeffs": [0.1, -0.01, 0.001, -0.0001, 0.0],
                },
                "valid_for_source_kinds": ["frame_sequence", "single_frame"],
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    telemetry = panel.import_uav_telemetry_file(telemetry_path)
    calibration = panel.import_uav_calibration_file(calibration_path)
    snapshot = panel.uav_cv_workspace.refresh_from_panel()

    assert panel.uav_cv_telemetry_bundle is telemetry
    assert panel.uav_cv_calibration_bundle is calibration
    assert panel.uav_cv_preflight_report is None
    assert snapshot["telemetry"]["sample_count"] == 2
    assert snapshot["calibration"]["calibration_id"] == "drone_cam_v1"
    assert "samples=2" in panel.uav_cv_workspace.telemetry_label.text()
    assert "drone_cam_v1" in panel.uav_cv_workspace.calibration_label.text()


def test_uav_workspace_dialog_import_source_file_uses_selected_path(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )

    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "uav"})},
    )()

    _configure_layout_panel(panel)
    image_path = tmp_path / "dialog_frame.png"
    ok = cv2.imwrite(str(image_path), np.zeros((8, 8, 3), dtype=np.uint8))
    assert ok

    monkeypatch.setattr(
        "screen_selector.cv.panel.uav_workspace.QFileDialog.getOpenFileName",
        lambda *_args, **_kwargs: (str(image_path), "Images (*.png)"),
    )
    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("Import must not show an error dialog.")
        ),
    )

    result = panel.uav_cv_workspace.import_source_file_from_dialog()

    assert result.source_bundle.source_id == "dialog_frame"
    assert panel.uav_cv_source_import is result
    assert panel.uav_cv_workspace.refresh_from_panel()["source"]["frame_count"] == 1


def test_uav_workspace_dialog_import_error_is_visible_to_user(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )

    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "uav"})},
    )()

    _configure_layout_panel(panel)
    bad_path = tmp_path / "telemetry.txt"
    bad_path.write_text("not telemetry\n", encoding="utf-8")
    warnings = []

    monkeypatch.setattr(
        "screen_selector.cv.panel.uav_workspace.QFileDialog.getOpenFileName",
        lambda *_args, **_kwargs: (str(bad_path), "All Files (*)"),
    )
    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda parent, title, message: warnings.append((parent, title, message)),
    )

    result = panel.uav_cv_workspace.import_telemetry_from_dialog()

    assert result is None
    assert len(warnings) == 1
    assert warnings[0][1] == "UAV telemetry import failed"
    assert "supports only .jsonl and .csv" in warnings[0][2]


def test_uav_workspace_run_plan_updates_panel_run(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )

    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "uav"})},
    )()
    panel.uav_cv_run_id = "run_panel_uav"
    panel.uav_cv_preflight_report = {"status": "stale", "diagnostics": []}

    _configure_layout_panel(panel)
    image_path = tmp_path / "run_frame.png"
    ok = cv2.imwrite(str(image_path), np.zeros((8, 8, 3), dtype=np.uint8))
    assert ok
    result = panel.import_uav_source_spec(
        {
            "source_kind": "image_file",
            "path": str(image_path),
            "source_id": "run_source",
            "source_ref": "run_frame",
            "timestamp_ms": 1000.0,
        }
    )
    panel.uav_cv_plan = {
        "schema_version": "uav-cv-plan.v1",
        "cv_mode": "uav",
        "plan_id": "uav_run_panel",
        "mission_id": "mission_run_panel",
        "source_bundle": result.source_bundle.to_dict(),
        "actions": [
            {
                "action_id": "action_detect",
                "action_type": "detection",
                "source_ref": "run_frame",
                "steps": [
                    {
                        "id": "detect",
                        "step_type": "detect_objects",
                        "params": {"threshold": 100, "min_area": 1},
                    }
                ],
            }
        ],
    }

    run = panel.uav_cv_workspace.run_plan_from_panel()

    assert run["run_id"] == "run_panel_uav"
    assert run["status"] == "completed"
    assert panel.uav_cv_run is run or panel.uav_cv_run == run
    assert panel.uav_cv_run_result.run.run_id == "run_panel_uav"
    assert panel.uav_cv_preflight_report["status"] == "ok"
    assert "run_panel_uav" in panel.uav_cv_workspace.run_label.text()
    assert "status=completed" in panel.uav_cv_workspace.run_label.text()
    assert "status=ok" in panel.uav_cv_workspace.preflight_label.text()


def test_uav_workspace_run_plan_persists_artifact_refs(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )
    _enable_uav_full_workflow_for_legacy_test(monkeypatch)

    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "uav"})},
    )()
    panel.uav_cv_store_root = tmp_path / "uav_cv_store"
    panel.uav_cv_session_id = "session_panel"
    panel.uav_cv_run_id = "run_panel_persisted"

    _configure_layout_panel(panel)
    image_path = tmp_path / "persisted_frame.png"
    ok = cv2.imwrite(str(image_path), np.zeros((8, 8, 3), dtype=np.uint8))
    assert ok
    result = panel.import_uav_source_spec(
        {
            "source_kind": "image_file",
            "path": str(image_path),
            "source_id": "persisted_source",
            "source_ref": "persisted_frame",
            "timestamp_ms": 1000.0,
        }
    )
    panel.uav_cv_plan = {
        "schema_version": "uav-cv-plan.v1",
        "cv_mode": "uav",
        "plan_id": "uav_run_persisted",
        "mission_id": "mission_run_persisted",
        "source_bundle": result.source_bundle.to_dict(),
        "actions": [
            {
                "action_id": "action_detect",
                "action_type": "detection",
                "source_ref": "persisted_frame",
                "steps": [
                    {
                        "id": "detect",
                        "step_type": "detect_objects",
                        "params": {"threshold": 100, "min_area": 1},
                    }
                ],
            }
        ],
    }

    run = panel.run_uav_plan()
    snapshot = panel.uav_cv_workspace.refresh_from_panel()

    assert run["run_id"] == "run_panel_persisted"
    assert run["artifact_refs"]["trace"] == "trace.json"
    assert run["artifact_refs"]["report"] == "artifacts/report.json"
    assert panel.uav_cv_stored_run["run_ref"].endswith("run.json")
    assert snapshot["evidence"]["artifact_ref_count"] >= 10
    assert snapshot["evidence"]["report_ref"] == "artifacts/report.json"
    assert "artifacts=" in panel.uav_cv_workspace.evidence_label.text()
    artifact_text = panel.uav_cv_workspace.artifact_refs_view.toPlainText()
    assert "trace: trace.json" in artifact_text
    assert "report: artifacts/report.json" in artifact_text

    run_root = (
        panel.uav_cv_store_root
        / panel.uav_cv_stored_run["run_ref"]
    ).parent
    trace_artifact = run_root / run["artifact_refs"]["trace"]
    telemetry_artifact = run_root / run["artifact_refs"]["telemetry"]
    calibration_artifact = run_root / run["artifact_refs"]["calibration"]
    trace_payload = json.loads(trace_artifact.read_text(encoding="utf-8"))
    trace_payload["traces"] = [
        {
            "stage": "preflight",
            "status": "ok",
            "diagnostics": [
                {
                    "code": "restored_preflight",
                    "severity": "warning",
                    "message": "restored from trace",
                }
            ],
            "telemetry": {
                "telemetry_id": "restored_telemetry",
                "sample_count": 2,
                "time_range_ms": [1000, 1250],
            },
            "calibration": {
                "calibration_id": "restored_calibration",
                "camera_model": "opencv_pinhole",
                "image_size": {"width": 1920, "height": 1080},
            },
        },
        *list(trace_payload.get("traces") or []),
    ]
    trace_artifact.write_text(
        json.dumps(trace_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    telemetry_artifact.write_text(
        json.dumps(
            {
                "schema_version": "uav-run-telemetry-evidence.v1",
                "run_id": "run_panel_persisted",
                "source_bundle_telemetry_ref": "telemetry/restored.json",
                "source_bundle_inline": {
                    "telemetry_id": "restored_telemetry",
                    "source_ref": "telemetry/restored.json",
                    "sample_count": 2,
                    "time_range_ms": [1000, 1250],
                },
                "frames": [{"source_ref": "persisted_frame"}],
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    calibration_artifact.write_text(
        json.dumps(
            {
                "schema_version": "uav-run-calibration-evidence.v1",
                "run_id": "run_panel_persisted",
                "source_bundle_calibration_ref": "calibration/restored.json",
                "source_bundle_inline": {
                    "calibration_id": "restored_calibration",
                    "camera_model": "opencv_pinhole",
                    "image_size": {"width": 1920, "height": 1080},
                },
                "frames": [{"source_ref": "persisted_frame"}],
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )

    panel.uav_cv_run = None
    panel.uav_cv_stored_run = None
    panel.uav_cv_source_import = None
    panel.uav_cv_source_bundle = None
    panel.uav_cv_input_bundle = None
    panel.uav_cv_telemetry_bundle = None
    panel.uav_cv_calibration_bundle = None
    load_warnings = []
    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda parent, title, message: load_warnings.append((parent, title, message)),
    )
    loaded = panel.uav_cv_workspace.load_latest_run_from_panel()
    loaded_snapshot = panel.uav_cv_workspace.refresh_from_panel()

    assert load_warnings == []
    assert loaded["run_id"] == "run_panel_persisted"
    assert panel.uav_cv_stored_run["run_ref"].endswith("run.json")
    assert panel.uav_cv_stored_run["trace_ref"].endswith("trace.json")
    assert loaded_snapshot["source"]["source_id"] == "persisted_source"
    assert loaded_snapshot["source"]["frame_count"] == 1
    assert loaded_snapshot["telemetry"]["telemetry_id"] == "restored_telemetry"
    assert loaded_snapshot["telemetry"]["sample_count"] == 2
    assert loaded_snapshot["calibration"]["calibration_id"] == "restored_calibration"
    assert loaded_snapshot["calibration"]["image_width"] == 1920
    assert loaded_snapshot["preflight"]["status"] == "ok"
    assert loaded_snapshot["preflight"]["diagnostics"] == 1
    assert loaded_snapshot["evidence"]["report_ref"] == "artifacts/report.json"
    assert panel.uav_cv_markup_links["markup_refs_ref"] == "artifacts/markup_refs.json"
    assert panel.uav_cv_markup_refs_ref == "artifacts/markup_refs.json"
    assert "candidate_count" in panel.uav_cv_markup_links
    assert loaded_snapshot["markup_links"]["available"] is True
    assert "run_panel_persisted" in panel.uav_cv_workspace.run_label.text()
    assert "persisted_source" in panel.uav_cv_workspace.source_label.text()
    assert "restored_telemetry" in panel.uav_cv_workspace.telemetry_label.text()
    assert "restored_calibration" in panel.uav_cv_workspace.calibration_label.text()
    assert "preflight: warning restored_preflight" in (
        panel.uav_cv_workspace.diagnostics_view.toPlainText()
    )

    review_draft = panel.uav_cv_workspace.prepare_review_draft_from_panel()
    export_draft = panel.uav_cv_workspace.prepare_export_draft_from_panel()
    draft_snapshot = panel.uav_cv_workspace.refresh_from_panel()

    assert review_draft["run_id"] == "run_panel_persisted"
    assert review_draft["decision"] == "needs_rework"
    assert review_draft["artifact_ref"] == "artifacts/report.json"
    assert panel.uav_cv_review_draft is review_draft or panel.uav_cv_review_draft == review_draft
    assert panel.uav_cv_review_draft_outcome["status"] == "preview"
    assert export_draft["run_id"] == "run_panel_persisted"
    assert export_draft["review_required"] is True
    assert export_draft["markup_refs_ref"] == "artifacts/markup_refs.json"
    assert export_draft["type_catalog_id"] == "uav"
    assert export_draft["metadata"]["draft_source"] == "uav_workspace"
    assert any(item["artifact_key"] == "report" for item in export_draft["artifacts"])
    assert panel.uav_cv_export_draft is export_draft or panel.uav_cv_export_draft == export_draft
    assert panel.uav_cv_export_draft_outcome["status"] == "blocked"
    assert draft_snapshot["review_draft"]["decision"] == "needs_rework"
    assert draft_snapshot["export_draft"]["artifacts"] >= 1
    assert draft_snapshot["export_draft"]["state"] == "draft"
    assert "needs_rework" in panel.uav_cv_workspace.review_label.text()
    assert "state=needs_rework" in panel.uav_cv_workspace.review_label.text()
    assert "review=true" in panel.uav_cv_workspace.export_label.text()
    assert "state=draft" in panel.uav_cv_workspace.export_label.text()

    applied_review = panel.uav_cv_workspace.apply_review_draft_from_panel()
    applied_snapshot = panel.uav_cv_workspace.refresh_from_panel()

    assert applied_review["decision_id"] == "review_run_panel_persisted_draft"
    assert applied_review["decision"] == "needs_rework"
    assert panel.uav_cv_review_draft is None
    assert panel.uav_cv_review_decision == applied_review
    assert applied_snapshot["review_draft"]["decision"] == "needs_rework"
    assert "needs_rework" in panel.uav_cv_workspace.review_label.text()
    assert "artifact=artifacts/report.json" in panel.uav_cv_workspace.review_label.text()

    export_warnings = []
    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda parent, title, message: export_warnings.append((parent, title, message)),
    )

    blocked_manifest = panel.uav_cv_workspace.apply_export_draft_from_panel()

    assert blocked_manifest == {}
    assert len(export_warnings) == 1
    assert export_warnings[0][1] == "Apply UAV evidence manifest failed"
    assert "review_required" in export_warnings[0][2]

    accepted_draft = dict(applied_review)
    accepted_draft["decision_id"] = "review_run_panel_persisted_accepted"
    accepted_draft["decision"] = "accepted"
    panel.uav_cv_review_draft = accepted_draft
    accepted_review = panel.uav_cv_workspace.apply_review_draft_from_panel()
    export_draft = panel.uav_cv_workspace.prepare_export_draft_from_panel()
    stale_export_draft = dict(export_draft)
    stale_export_draft["markup_refs_ref"] = "artifacts/stale_markup_refs.json"
    panel.uav_cv_export_draft = stale_export_draft
    stale_export_warnings = []
    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda parent, title, message: stale_export_warnings.append((parent, title, message)),
    )
    stale_manifest = panel.uav_cv_workspace.apply_export_draft_from_panel()

    assert stale_manifest == {}
    assert len(stale_export_warnings) == 1
    assert "markup_refs_ref" in stale_export_warnings[0][2]

    panel.uav_cv_export_draft = export_draft
    export_manifest = panel.uav_cv_workspace.apply_export_draft_from_panel()
    export_snapshot = panel.uav_cv_workspace.refresh_from_panel()

    assert accepted_review["decision"] == "accepted"
    assert export_draft["review_decision_refs"] == [
        "review/decisions.jsonl#review_run_panel_persisted_accepted"
    ]
    assert export_manifest["run_id"] == "run_panel_persisted"
    assert export_manifest["review_required"] is True
    assert export_manifest["markup_refs_ref"].endswith("artifacts/markup_refs.json")
    assert export_manifest["type_catalog_id"] == "uav"
    assert export_manifest["metadata"]["draft_source"] == "uav_workspace"
    assert panel.uav_cv_export_draft is None
    assert panel.uav_cv_export_manifest == export_manifest
    assert export_snapshot["export_draft"]["artifacts"] >= 1
    assert export_snapshot["export_draft"]["state"] == "exported"
    assert export_snapshot["export_draft"]["review_ref_count"] >= 1
    assert "review=true" in panel.uav_cv_workspace.export_label.text()
    assert "state=exported" in panel.uav_cv_workspace.export_label.text()
    assert "review_refs=" in panel.uav_cv_workspace.export_label.text()

    panel.uav_cv_review_decision = None
    panel.uav_cv_export_manifest = None
    panel.uav_cv_export_draft = None
    store_backed_export_draft = panel.uav_cv_workspace.prepare_export_draft_from_panel()

    assert store_backed_export_draft["review_decision_refs"] == [
        "review/decisions.jsonl#review_run_panel_persisted_accepted"
    ]

    panel.uav_cv_run = None
    restored = panel.uav_cv_workspace.load_latest_run_from_panel()
    restored_snapshot = panel.uav_cv_workspace.refresh_from_panel()

    assert restored["run_id"] == "run_panel_persisted"
    assert panel.uav_cv_review_decision["decision_id"] == (
        "review_run_panel_persisted_accepted"
    )
    assert panel.uav_cv_export_manifest["run_id"] == "run_panel_persisted"
    assert restored_snapshot["review_draft"]["decision"] == "accepted"
    assert restored_snapshot["export_draft"]["artifacts"] >= 1
    assert restored_snapshot["export_draft"]["state"] == "exported"

    from screen_selector.cv.uav.store import UavCvRunStore

    store = UavCvRunStore.at(
        panel.uav_cv_store_root,
        session_id=panel.uav_cv_session_id,
    )
    decisions = store.list_review_decisions()

    assert len(decisions) == 2
    assert decisions[0].decision_id == "review_run_panel_persisted_draft"
    assert decisions[0].artifact_ref == "artifacts/report.json"
    assert decisions[1].decision_id == "review_run_panel_persisted_accepted"
    persisted_export = store.read_export_manifest()
    assert persisted_export.run_id == "run_panel_persisted"
    assert persisted_export.markup_refs_ref.endswith("artifacts/markup_refs.json")
    assert persisted_export.type_catalog_id == "uav"
    assert persisted_export.metadata["draft_source"] == "uav_workspace"


def test_uav_workspace_export_draft_includes_terminal_output_artifacts(monkeypatch):
    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )
    _enable_uav_full_workflow_for_legacy_test(monkeypatch)

    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "uav"})},
    )()
    panel.uav_cv_run = {
        "schema_version": "uav-cv-run.v1",
        "run_id": "run_terminal_artifacts",
        "plan_id": "uav_terminal_artifacts",
        "status": "completed",
        "artifact_refs": {
            "report": "artifacts/report.json",
            "markup_refs": "artifacts/markup_refs.json",
        },
        "outputs": {
            "action_geojson": {
                "artifacts": {
                    "geojson_observations": {
                        "path": "artifacts/action_geojson__geojson_observations.geojson",
                        "artifact_role": "uav_geojson",
                        "format": "geojson",
                        "media_type": "application/geo+json",
                        "review_required": True,
                    }
                }
            }
        },
        "diagnostics": [],
    }

    _configure_layout_panel(panel)
    draft = panel.uav_cv_workspace.prepare_export_draft_from_panel()
    snapshot = panel.uav_cv_workspace.refresh_from_panel()

    artifact_rows = {
        item["artifact_key"]: item for item in draft["artifacts"]
    }
    assert "report" in artifact_rows
    assert draft["markup_refs_ref"] == "artifacts/markup_refs.json"
    assert draft["type_catalog_id"] == "uav"
    assert snapshot["export_draft"]["markup_refs_ref"] == "artifacts/markup_refs.json"
    assert "markup_refs=yes" in panel.uav_cv_workspace.export_label.text()
    assert "catalog=uav" in panel.uav_cv_workspace.export_label.text()
    assert artifact_rows["geojson_observations"]["artifact_ref"] == (
        "artifacts/action_geojson__geojson_observations.geojson"
    )
    assert artifact_rows["geojson_observations"]["format"] == "geojson"
    assert artifact_rows["geojson_observations"]["media_type"] == "application/geo+json"
    assert artifact_rows["geojson_observations"]["review_required"] is True


def test_uav_workspace_export_preview_uses_markup_candidate_review(monkeypatch):
    from screen_selector.cv.panel.uav_workspace import _accepted_review_refs_from_store

    panel = SimpleNamespace(
        uav_cv_store_root="store-root",
        uav_cv_session_id="session_markup_preview",
        uav_cv_stored_run={"run_ref": "runs/run_markup_preview/run.json"},
    )
    decision = SimpleNamespace(
        run_id="run_markup_preview",
        run_ref="runs/run_markup_preview/run.json",
        artifact_ref="artifacts/detections.jsonl",
        markup_candidate_id="uav:run_markup_preview:action_detect:detection:det_1",
        decision="accepted",
        decision_id="review_markup_preview",
    )

    class _Store:
        def list_review_decisions(self):
            return (decision,)

    monkeypatch.setattr(
        "screen_selector.cv.uav.store.UavCvRunStore.at",
        lambda root, session_id: _Store(),
    )

    refs = _accepted_review_refs_from_store(
        panel,
        run_payload={"run_id": "run_markup_preview"},
        artifact_rows=[
            {
                "artifact_key": "markup_refs",
                "artifact_ref": "artifacts/markup_refs.json",
            }
        ],
    )

    assert refs == ["review/decisions.jsonl#review_markup_preview"]


def test_uav_workspace_applies_markup_promotion_patch_to_canvas(monkeypatch):
    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )
    _enable_uav_full_workflow_for_legacy_test(monkeypatch)

    class _Canvas(_CanonicalApplyCanvasStub):
        def __init__(self):
            self.elements_cache = {}
            self.added = []

        def add_element(self, element):
            self.elements_cache[element.id] = element
            self.added.append(element)

    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "uav"})},
    )()
    panel.canvas_controller = _Canvas()
    panel.uav_cv_run = {
        "schema_version": "uav-cv-run.v1",
        "run_id": "run_promote_panel",
        "plan_id": "plan_promote_panel",
        "status": "completed",
        "artifact_refs": {
            "detections": "artifacts/detections.jsonl",
            "markup_refs": "artifacts/markup_refs.json",
        },
        "outputs": {
            "action_detect": {
                "data": {
                    "uav": {
                        "detections": [
                            {
                                "detection_id": "det_1",
                                "frame_id": "frame_1",
                                "class_label": "vehicle",
                                "bbox": {
                                    "x": 11,
                                    "y": 13,
                                    "width": 17,
                                    "height": 19,
                                },
                            }
                        ]
                    }
                }
            }
        },
        "diagnostics": [],
    }
    candidate_id = "uav:run_promote_panel:action_detect:detection:det_1"
    panel.uav_cv_review_decision = {
        "schema_version": "uav-cv-review-decision.v2",
        "decision_id": "review_promote_panel",
        "run_id": "run_promote_panel",
        "artifact_ref": "artifacts/detections.jsonl",
        "markup_candidate_id": candidate_id,
        "type_catalog_id": "uav",
        "type_id": "VEHICLE",
        "decision": "accepted",
        "notes": "Vehicle accepted.",
    }
    warnings = []
    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda parent, title, message: warnings.append((parent, title, message)),
    )

    _configure_layout_panel(panel)
    patch = panel.uav_cv_workspace.prepare_promotion_patch_from_panel()
    prepared_snapshot = panel.uav_cv_workspace.refresh_from_panel()
    result = panel.uav_cv_workspace.apply_promotion_patch_from_panel()
    applied_snapshot = panel.uav_cv_workspace.refresh_from_panel()

    assert warnings == []
    assert patch["markup_candidate_id"] == candidate_id
    assert patch["operations"][0]["payload"]["type_catalog_id"] == "uav"
    assert prepared_snapshot["promotion_patch"]["state"] == "draft"
    assert result["applied"] is True
    assert result["element_id"] in panel.canvas_controller.elements_cache
    element = panel.canvas_controller.elements_cache[result["element_id"]]
    assert element.type_catalog_id == "uav"
    assert element.type_id == "VEHICLE"
    assert element.description_human == "Vehicle accepted."
    assert element.x1 == 11
    assert element.y1 == 13
    assert element.width == 17
    assert element.height == 19
    assert element.properties["mode_package_ref"] == "artifacts/markup_refs.json"
    assert panel.uav_cv_markup_promotion_patch is None
    assert panel.uav_cv_markup_promotion_result["element_id"] == result["element_id"]
    assert applied_snapshot["promotion_patch"]["state"] == "applied"
    assert applied_snapshot["canonical_evidence"]["state"] == "degraded"
    assert applied_snapshot["canonical_evidence"]["target_kind"] == "element"
    assert applied_snapshot["canonical_evidence"]["target_ref"] == result["element_id"]
    assert applied_snapshot["canonical_evidence"]["selection_source"] == (
        "latest_apply"
    )
    assert applied_snapshot["canonical_evidence"]["artifact_health"] == "warning"
    assert applied_snapshot["canonical_evidence"]["artifact_health_reason"] == (
        "store_unavailable"
    )
    assert "source_provenance_missing" in applied_snapshot["canonical_evidence"][
        "source_preview"
    ]["blockers"]
    assert "source_preview_unavailable" in applied_snapshot["canonical_evidence"][
        "blockers"
    ]
    assert panel.uav_cv_workspace.canonical_evidence_panel.isHidden() is False


def test_industrial_workspace_applies_markup_promotion_patch_to_canvas(monkeypatch):
    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )

    class _Canvas(_CanonicalApplyCanvasStub):
        def __init__(self):
            self.elements_cache = {}
            self.added = []

        def add_element(self, element):
            self.elements_cache[element.id] = element
            self.added.append(element)

    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "industrial"})},
    )()
    panel.canvas_controller = _Canvas()
    panel.industrial_cv_run = {
        "schema_version": "industrial-cv-run.v1",
        "run_id": "run_industrial_promote_panel",
        "plan_id": "plan_industrial_promote_panel",
        "status": "completed",
        "artifact_refs": {
            "markup_refs": "artifacts/markup_refs.json",
        },
        "outputs": {
            "action_measure": {
                "data": {
                    "industrial": {
                        "components": [
                            {
                                "component_id": "part_1",
                                "label": "bracket",
                                "bbox": {
                                    "x": 21,
                                    "y": 23,
                                    "width": 31,
                                    "height": 37,
                                },
                            }
                        ]
                    }
                }
            }
        },
        "diagnostics": [],
    }
    candidate_id = (
        "industrial:run_industrial_promote_panel:action_measure:component:part_1"
    )
    panel.industrial_cv_review_decision = {
        "schema_version": "industrial-cv-review-decision.v2",
        "decision_id": "review_industrial_promote_panel",
        "run_id": "run_industrial_promote_panel",
        "artifact_ref": "artifacts/markup_refs.json",
        "markup_candidate_id": candidate_id,
        "decision": "accepted",
        "notes": "Part accepted.",
    }
    warnings = []
    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda parent, title, message: warnings.append((parent, title, message)),
    )
    monkeypatch.setattr(
        "screen_selector.cv.panel.industrial_workspace.QMessageBox.question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes,
    )

    _configure_layout_panel(panel)
    assert panel.industrial_cv_workspace.prepare_promotion_patch_btn.isEnabled() is True
    assert panel.industrial_cv_workspace.apply_promotion_patch_btn.isEnabled() is False

    patch = panel.industrial_cv_workspace.prepare_promotion_patch_from_panel()
    prepared_snapshot = panel.industrial_cv_workspace.refresh_from_panel()

    assert patch["markup_candidate_id"] == candidate_id
    assert warnings == []
    assert prepared_snapshot["workflow"]["workflow_ready"] is False
    assert prepared_snapshot["promotion_patch"]["available"] is True
    assert panel.canvas_controller.elements_cache == {}
    assert panel.industrial_cv_markup_promotion_patch == patch

    result = panel.industrial_cv_workspace.apply_promotion_patch_from_panel()
    applied_snapshot = panel.industrial_cv_workspace.refresh_from_panel()

    assert result == {}
    assert len(warnings) == 1
    assert warnings[0][1] == "Apply Industrial candidate to canonical markup failed"
    assert "requires configured store_root" in warnings[0][2]
    assert panel.canvas_controller.elements_cache == {}
    assert applied_snapshot["promotion_patch"]["state"] == "draft"


def test_ground_robotics_workspace_is_not_installed_while_mode_is_deferred(monkeypatch):
    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )

    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "ground_robotics"})},
    )()

    _configure_layout_panel(panel, expected_unavailable=True)

    assert getattr(panel, "ground_robotics_cv_workspace", None) is None


def test_general_image_workspace_applies_markup_promotion_patch_to_canvas(monkeypatch):
    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )

    class _Canvas(_CanonicalApplyCanvasStub):
        def __init__(self):
            self.elements_cache = {}
            self.added = []

        def add_element(self, element):
            self.elements_cache[element.id] = element
            self.added.append(element)

    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "general"})},
    )()
    panel.canvas_controller = _Canvas()
    candidate_id = "general_image:general_panel:object_detection:object_panel"
    panel.mw.canvas_controller = panel.canvas_controller
    panel.general_image_cv_markup_refs = {
        "schema_version": "cv-mode-markup-refs.v1",
        "type_namespace": "screph.general_image",
        "type_catalog_id": "general_image",
        "source_id": "general_panel",
        "summary": {
            "candidate_count": 1,
            "by_evidence_kind": {"object_detection": 1},
        },
        "refs": [
            {
                "schema_version": "cv-mode-markup-ref.v1",
                "markup_candidate_id": candidate_id,
                "evidence_kind": "object_detection",
                "evidence_id": "object_panel",
                "source_id": "general_panel",
                "type_namespace": "screph.general_image",
                "type_catalog_id": "general_image",
                "type_id": "OBJECT",
                "source_artifact_ref": "artifacts/general_candidates.json",
                "geometry": {
                    "type": "bbox",
                    "space": "image_px",
                    "bbox": {"x": 51, "y": 57, "width": 61, "height": 63},
                },
            }
        ],
    }
    panel.general_image_cv_review_decision = {
        "schema_version": "cv-mode-markup-review-decision.v2",
        "decision_id": "review_general_promote_panel",
        "source_id": "general_panel",
        "artifact_ref": "artifacts/general_candidates.json",
        "markup_candidate_id": candidate_id,
        "type_catalog_id": "general_image",
        "type_id": "OBJECT",
        "decision": "accepted",
        "notes": "General object accepted.",
    }
    warnings = []
    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda parent, title, message: warnings.append((parent, title, message)),
    )

    _configure_layout_panel(panel)
    patch = panel.general_image_cv_workspace.prepare_promotion_patch_from_panel()
    prepared_snapshot = panel.general_image_cv_workspace.refresh_from_panel()
    result = panel.general_image_cv_workspace.apply_promotion_patch_from_panel()
    applied_snapshot = panel.general_image_cv_workspace.refresh_from_panel()

    assert warnings == []
    assert panel.general_image_cv_workspace.isHidden() is False
    assert patch["markup_candidate_id"] == candidate_id
    assert patch["operations"][0]["payload"]["type_catalog_id"] == "general_image"
    assert prepared_snapshot["promotion_patch"]["state"] == "draft"
    assert result["applied"] is True
    assert result["element_id"] in panel.canvas_controller.elements_cache
    element = panel.canvas_controller.elements_cache[result["element_id"]]
    assert element.type_catalog_id == "general_image"
    assert element.type_id == "OBJECT"
    assert element.description_human == "General object accepted."
    assert element.x1 == 51
    assert element.y1 == 57
    assert element.width == 61
    assert element.height == 63
    assert panel.general_image_cv_markup_promotion_patch is None
    assert (
        panel.general_image_cv_markup_promotion_result["element_id"]
        == result["element_id"]
    )
    assert applied_snapshot["promotion_patch"]["state"] == "applied"


def test_general_and_gui_workspaces_apply_regions_as_canonical_features(monkeypatch):
    from screen_selector.selector.domain.geometry import GeometryKind, GeometryV1

    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )

    geometry = GeometryV1(
        kind=GeometryKind.POLYGON,
        points=((10, 10), (10, 30), (30, 30), (30, 10)),
        coordinate_space="screenshot_raw_px",
        source_size=(100, 80),
        source_revision="source-r1",
    ).to_payload()

    for app_mode, catalog_id, panel_prefix in (
        ("general", "general_image", "general_image_cv"),
        ("gui_automation", "gui_automation", "gui_automation_cv"),
    ):
        class _Canvas(_CanonicalApplyCanvasStub):
            def __init__(self):
                self.elements_cache = {}
                self.features_cache = {}

            def add_element(self, element):
                self.elements_cache[element.id] = element

            def add_feature(self, feature):
                self.features_cache[feature.id] = feature

        candidate_id = f"{catalog_id}:corrected_source:region:component_1"
        panel = _build_panel_stub()
        panel.mw = type(
            "_MW",
            (),
            {"settings_manager": _SettingsStub({"cv.app_mode": app_mode})},
        )()
        panel.canvas_controller = _Canvas()
        panel.mw.canvas_controller = panel.canvas_controller
        setattr(
            panel,
            f"{panel_prefix}_markup_refs",
            {
                "schema_version": "cv-mode-markup-refs.v1",
                "type_namespace": f"screph.{catalog_id}",
                "type_catalog_id": catalog_id,
                "source_id": "corrected_source",
                "summary": {
                    "candidate_count": 1,
                    "by_evidence_kind": {"region": 1},
                },
                "refs": [
                    {
                        "schema_version": "cv-mode-markup-ref.v1",
                        "markup_candidate_id": candidate_id,
                        "evidence_kind": "region",
                        "evidence_id": "component_1",
                        "source_id": "corrected_source",
                        "type_namespace": f"screph.{catalog_id}",
                        "type_catalog_id": catalog_id,
                        "type_id": "REGION",
                        "source_artifact_ref": "",
                        "geometry": geometry,
                    }
                ],
            },
        )
        setattr(
            panel,
            f"{panel_prefix}_review_decision",
            {
                "schema_version": "cv-mode-markup-review-decision.v2",
                "decision_id": f"accept_{catalog_id}_region",
                "source_id": "corrected_source",
                "artifact_ref": "",
                "markup_candidate_id": candidate_id,
                "type_catalog_id": catalog_id,
                "type_id": "REGION",
                "decision": "accepted",
            },
        )
        markup_refs_ref = "sources/corrected_source/artifacts/markup_refs.json"
        setattr(panel, f"{panel_prefix}_markup_refs_ref", markup_refs_ref)

        _configure_layout_panel(panel)
        workspace = getattr(panel, f"{catalog_id}_cv_workspace")
        patch = workspace.prepare_promotion_patch_from_panel()
        result = workspace.apply_promotion_patch_from_panel()

        assert patch["target_kind"] == "feature"
        assert result["target_kind"] == "feature"
        assert result["feature_id"] in panel.canvas_controller.features_cache
        assert panel.canvas_controller.elements_cache == {}
        feature = panel.canvas_controller.features_cache[result["feature_id"]]
        assert feature.geometry.geometry_v1.to_payload() == geometry
        assert feature.properties["mode_package_ref"] == markup_refs_ref
        assert "corrected.png" not in json.dumps(patch, sort_keys=True)


def test_general_image_workspace_loads_persisted_markup_store(monkeypatch, tmp_path):
    from screen_selector.cv.mode_markup import (
        ModeMarkupRefPackage,
        ModeMarkupReviewDecision,
        make_mode_markup_ref,
    )
    from screen_selector.cv.mode_markup_store import ModeMarkupStore

    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )

    class _Canvas(_CanonicalApplyCanvasStub):
        def __init__(self):
            self.elements_cache = {}

        def add_element(self, element):
            self.elements_cache[element.id] = element

    store = ModeMarkupStore.at(
        tmp_path / "general_store",
        session_id="session_general_workspace_store",
        type_catalog_id="general_image",
    )
    ref = make_mode_markup_ref(
        source_id="general_store_source",
        catalog_id="general_image",
        type_value="OBJECT",
        evidence_kind="object_detection",
        evidence_id="object_store_panel",
        source_artifact_ref="artifacts/general_candidates.json",
        geometry={
            "type": "bbox",
            "space": "image_px",
            "bbox": {"x": 31, "y": 37, "width": 41, "height": 43},
        },
    )
    store.persist_markup_refs(
        ModeMarkupRefPackage(
            source_id="general_store_source",
            type_catalog_id="general_image",
            refs=(ref,),
        )
    )
    store.append_review_decision(
        ModeMarkupReviewDecision(
            decision_id="review_general_workspace_store",
            source_id="general_store_source",
            artifact_ref="artifacts/general_candidates.json",
            markup_candidate_id=ref.markup_candidate_id,
            type_catalog_id="general_image",
            type_id="OBJECT",
            decision="accepted",
            notes="Persisted general object.",
        )
    )
    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "general"})},
    )()
    panel.canvas_controller = _Canvas()
    panel.general_image_cv_store_root = store.root
    panel.mw.canvas_controller = panel.canvas_controller
    panel.general_image_cv_session_id = store.session_id

    _configure_layout_panel(panel)
    snapshot = panel.general_image_cv_workspace.refresh_from_panel()
    patch = panel.general_image_cv_workspace.prepare_promotion_patch_from_panel()
    result = panel.general_image_cv_workspace.apply_promotion_patch_from_panel()

    assert snapshot["markup"]["source_id"] == "general_store_source"
    assert snapshot["review"]["decision_id"] == "review_general_workspace_store"
    assert patch["markup_candidate_id"] == ref.markup_candidate_id
    assert patch["markup_refs_ref"] == (
        "sources/general_store_source/artifacts/markup_refs.json"
    )
    assert patch["operations"][0]["payload"]["properties"]["markup_refs_ref"] == (
        "sources/general_store_source/artifacts/markup_refs.json"
    )
    assert result["element_id"] in panel.canvas_controller.elements_cache
    element = panel.canvas_controller.elements_cache[result["element_id"]]
    assert element.type_catalog_id == "general_image"
    assert element.description_human == "Persisted general object."
    assert element.properties["source_artifact_ref"] == "artifacts/general_candidates.json"
    assert element.properties["markup_refs_ref"] == (
        "sources/general_store_source/artifacts/markup_refs.json"
    )
    assert element.properties["mode_package_ref"] == (
        "sources/general_store_source/artifacts/markup_refs.json"
    )


def test_gui_automation_workspace_applies_markup_promotion_patch_to_canvas(monkeypatch):
    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )

    class _Canvas(_CanonicalApplyCanvasStub):
        def __init__(self):
            self.elements_cache = {}
            self.added = []

        def add_element(self, element):
            self.elements_cache[element.id] = element
            self.added.append(element)

    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "gui_automation"})},
    )()
    panel.canvas_controller = _Canvas()
    candidate_id = "gui_automation:gui_panel:click_target:save_button"
    panel.gui_automation_cv_markup_refs = {
        "schema_version": "cv-mode-markup-refs.v1",
        "type_namespace": "screph.gui_automation",
        "type_catalog_id": "gui_automation",
        "source_id": "gui_panel",
        "summary": {
            "candidate_count": 1,
            "by_evidence_kind": {"click_target": 1},
        },
        "refs": [
            {
                "schema_version": "cv-mode-markup-ref.v1",
                "markup_candidate_id": candidate_id,
                "evidence_kind": "click_target",
                "evidence_id": "save_button",
                "source_id": "gui_panel",
                "type_namespace": "screph.gui_automation",
                "type_catalog_id": "gui_automation",
                "type_id": "REGION",
                "source_artifact_ref": "artifacts/gui_candidates.json",
                "geometry": {
                    "type": "bbox",
                    "space": "frame_px",
                    "bbox": {"x": 71, "y": 73, "width": 75, "height": 77},
                },
            }
        ],
    }
    panel.gui_automation_cv_review_decision = {
        "schema_version": "cv-mode-markup-review-decision.v2",
        "decision_id": "review_gui_promote_panel",
        "source_id": "gui_panel",
        "artifact_ref": "artifacts/gui_candidates.json",
        "markup_candidate_id": candidate_id,
        "type_catalog_id": "gui_automation",
        "type_id": "REGION",
        "decision": "accepted",
        "notes": "Save button accepted.",
    }
    warnings = []
    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda parent, title, message: warnings.append((parent, title, message)),
    )

    _configure_layout_panel(panel)
    patch = panel.gui_automation_cv_workspace.prepare_promotion_patch_from_panel()
    prepared_snapshot = panel.gui_automation_cv_workspace.refresh_from_panel()
    result = panel.gui_automation_cv_workspace.apply_promotion_patch_from_panel()
    applied_snapshot = panel.gui_automation_cv_workspace.refresh_from_panel()

    assert warnings == []
    assert panel.gui_automation_cv_workspace.isHidden() is False
    assert panel.general_image_cv_workspace.isHidden() is True
    assert patch["markup_candidate_id"] == candidate_id
    assert patch["operations"][0]["payload"]["type_catalog_id"] == "gui_automation"
    assert patch["operations"][0]["payload"]["type_id"] == "REGION"
    assert "element_type" not in patch["operations"][0]["payload"]  # plain region
    assert prepared_snapshot["promotion_patch"]["state"] == "draft"
    assert result["applied"] is True
    assert result["element_id"] in panel.canvas_controller.elements_cache
    element = panel.canvas_controller.elements_cache[result["element_id"]]
    assert element.type_catalog_id == "gui_automation"
    assert element.type_id == "REGION"
    assert element.description_human == "Save button accepted."
    assert element.x1 == 71
    assert element.y1 == 73
    assert element.width == 75
    assert element.height == 77
    assert panel.gui_automation_cv_markup_promotion_patch is None
    assert (
        panel.gui_automation_cv_markup_promotion_result["element_id"]
        == result["element_id"]
    )
    assert applied_snapshot["promotion_patch"]["state"] == "applied"


def test_gui_automation_workspace_loads_persisted_markup_store(monkeypatch, tmp_path):
    from screen_selector.cv.mode_markup import (
        ModeMarkupRefPackage,
        ModeMarkupReviewDecision,
        make_mode_markup_ref,
    )
    from screen_selector.cv.mode_markup_store import ModeMarkupStore

    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )

    class _Canvas(_CanonicalApplyCanvasStub):
        def __init__(self):
            self.elements_cache = {}

        def add_element(self, element):
            self.elements_cache[element.id] = element

    store = ModeMarkupStore.at(
        tmp_path / "gui_store",
        session_id="session_gui_workspace_store",
        type_catalog_id="gui_automation",
    )
    ref = make_mode_markup_ref(
        source_id="gui_store_source",
        catalog_id="gui_automation",
        type_value="REGION",
        evidence_kind="click_target",
        evidence_id="store_button",
        source_artifact_ref="artifacts/gui_candidates.json",
        geometry={
            "type": "bbox",
            "space": "frame_px",
            "bbox": {"x": 42, "y": 44, "width": 46, "height": 48},
        },
    )
    store.persist_markup_refs(
        ModeMarkupRefPackage(
            source_id="gui_store_source",
            type_catalog_id="gui_automation",
            refs=(ref,),
        )
    )
    store.append_review_decision(
        ModeMarkupReviewDecision(
            decision_id="review_gui_workspace_store",
            source_id="gui_store_source",
            artifact_ref="artifacts/gui_candidates.json",
            markup_candidate_id=ref.markup_candidate_id,
            type_catalog_id="gui_automation",
            type_id="REGION",
            decision="accepted",
            notes="Persisted GUI button.",
        )
    )
    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "gui_automation"})},
    )()
    panel.canvas_controller = _Canvas()
    panel.gui_automation_cv_store_root = store.root
    panel.gui_automation_cv_session_id = store.session_id

    _configure_layout_panel(panel)
    snapshot = panel.gui_automation_cv_workspace.refresh_from_panel()
    patch = panel.gui_automation_cv_workspace.prepare_promotion_patch_from_panel()
    result = panel.gui_automation_cv_workspace.apply_promotion_patch_from_panel()

    assert snapshot["markup"]["source_id"] == "gui_store_source"
    assert snapshot["review"]["decision_id"] == "review_gui_workspace_store"
    assert patch["markup_candidate_id"] == ref.markup_candidate_id
    assert patch["markup_refs_ref"] == (
        "sources/gui_store_source/artifacts/markup_refs.json"
    )
    assert patch["operations"][0]["payload"]["properties"]["markup_refs_ref"] == (
        "sources/gui_store_source/artifacts/markup_refs.json"
    )
    assert result["element_id"] in panel.canvas_controller.elements_cache
    element = panel.canvas_controller.elements_cache[result["element_id"]]
    assert element.type_catalog_id == "gui_automation"
    assert element.element_type.value == "generic"
    assert element.description_human == "Persisted GUI button."
    assert element.properties["source_artifact_ref"] == "artifacts/gui_candidates.json"
    assert element.properties["markup_refs_ref"] == (
        "sources/gui_store_source/artifacts/markup_refs.json"
    )
    assert element.properties["mode_package_ref"] == (
        "sources/gui_store_source/artifacts/markup_refs.json"
    )


def test_uav_workspace_load_latest_run_artifact_error_is_visible(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )

    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "uav"})},
    )()
    panel.uav_cv_store_root = tmp_path / "uav_cv_store"
    panel.uav_cv_session_id = "session_broken_artifact"
    panel.uav_cv_run_id = "run_broken_artifact"

    _configure_layout_panel(panel)
    image_path = tmp_path / "broken_artifact_frame.png"
    ok = cv2.imwrite(str(image_path), np.zeros((8, 8, 3), dtype=np.uint8))
    assert ok
    result = panel.import_uav_source_spec(
        {
            "source_kind": "image_file",
            "path": str(image_path),
            "source_id": "broken_artifact_source",
            "source_ref": "broken_artifact_frame",
            "timestamp_ms": 1000.0,
        }
    )
    panel.uav_cv_plan = {
        "schema_version": "uav-cv-plan.v1",
        "cv_mode": "uav",
        "plan_id": "uav_broken_artifact",
        "mission_id": "mission_broken_artifact",
        "source_bundle": result.source_bundle.to_dict(),
        "actions": [
            {
                "action_id": "action_detect",
                "action_type": "detection",
                "source_ref": "broken_artifact_frame",
                "steps": [
                    {
                        "id": "detect",
                        "step_type": "detect_objects",
                        "params": {"threshold": 100, "min_area": 1},
                    }
                ],
            }
        ],
    }

    run = panel.run_uav_plan()
    run_root = (
        panel.uav_cv_store_root
        / panel.uav_cv_stored_run["run_ref"]
    ).parent
    (run_root / run["artifact_refs"]["source_bundle"]).unlink()
    warnings = []

    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda parent, title, message: warnings.append((parent, title, message)),
    )

    loaded = panel.uav_cv_workspace.load_latest_run_from_panel()

    assert loaded == {}
    assert len(warnings) == 1
    assert warnings[0][1] == "Load latest UAV run failed"
    assert "Stored UAV artifact is missing" in warnings[0][2]


def test_uav_workspace_apply_review_draft_error_is_visible(monkeypatch):
    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )

    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "uav"})},
    )()
    warnings = []

    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda parent, title, message: warnings.append((parent, title, message)),
    )

    _configure_layout_panel(panel)
    applied = panel.uav_cv_workspace.apply_review_draft_from_panel()

    assert applied == {}
    assert len(warnings) == 1
    assert warnings[0][1] == "Apply UAV candidate decision failed"
    assert "UAV candidate decision draft is required" in warnings[0][2]


def test_uav_workspace_apply_export_draft_error_is_visible(monkeypatch):
    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.MethodParamsEditor",
        _DummyMethodParamsEditor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace.CVMethodFlowWorkspace",
        _DummyPipelineWorkspace,
    )

    panel = _build_panel_stub()
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _SettingsStub({"cv.app_mode": "uav"})},
    )()
    warnings = []

    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda parent, title, message: warnings.append((parent, title, message)),
    )

    _configure_layout_panel(panel)
    manifest = panel.uav_cv_workspace.apply_export_draft_from_panel()

    assert manifest == {}
    assert len(warnings) == 1
    assert warnings[0][1] == "Apply UAV evidence manifest failed"
    assert "uav_core_workflow_not_ready" in warnings[0][2]


class _BrokenSettingsStub:
    def get_setting(self, *_args, **_kwargs):
        raise RuntimeError("boom")


def _panel_settings_state(**overrides):
    state = {
        "apply_to_full_image": False,
        "auto_apply_future_selection": False,
        "segment_geometry": "",
        "save_segments_mode": "",
        "per_segment_color": False,
        "control_values": {},
    }
    state.update(overrides)
    return SimpleNamespace(**state)


def test_update_overlay_if_any_skips_source_guard_when_no_mask(monkeypatch):
    calls = []
    panel = SimpleNamespace(
        show_overlay_chk=SimpleNamespace(isChecked=lambda: True),
        last_mask=None,
    )
    monkeypatch.setattr(
        cvp_overlay,
        "real_source_pixmap",
        lambda *_args, **_kwargs: calls.append(_kwargs) or None,
    )

    cvp_overlay.update_overlay_if_any(panel)

    assert calls == []


def test_restore_ui_state_resets_restoring_flag_after_failure(monkeypatch):
    panel = _build_panel_stub()
    panel._restoring_ui_state = False
    panel.pipeline_editor = None
    panel._on_delegate_algo_toggled = lambda *_args: None
    panel.mw = type(
        "_MW",
        (),
        {"settings_manager": _BrokenSettingsStub()},
    )()

    monkeypatch.setattr(
        "screen_selector.cv.panel.state.logger.exception",
        lambda *args, **kwargs: None,
    )

    restore_ui_state(panel)

    assert panel._restoring_ui_state is False


def test_restore_ui_state_blocks_control_value_signals(monkeypatch):
    panel = _build_panel_stub()
    panel._restoring_ui_state = False
    panel.pipeline_editor = None
    panel._on_delegate_algo_toggled = lambda *_args: None
    panel.mw = type("_MW", (), {"settings_manager": _SettingsStub()})()
    signal_calls = []
    panel.alpha_slider.valueChanged.connect(
        lambda *_args: signal_calls.append("alpha")
    )
    panel.show_overlay_chk.toggled.connect(
        lambda *_args: signal_calls.append("show")
    )

    monkeypatch.setattr(
        "screen_selector.cv.panel.state.cv_panel_settings_for_panel",
        lambda _panel: _panel_settings_state(
            control_values={"alpha_slider": 77, "show_overlay_chk": True}
        ),
    )
    monkeypatch.setattr(
        "vision.auto_tune.config.get_config",
        lambda *_args, **_kwargs: SimpleNamespace(
            llm=SimpleNamespace(delegate_algorithm_selection=False)
        ),
    )

    restore_ui_state(panel)

    assert panel.alpha_slider.value() == 77
    assert panel.show_overlay_chk.isChecked() is True
    assert signal_calls == []


def test_retranslate_panel_survives_tooltip_and_pipeline_refresh_failures(monkeypatch):
    panel = _build_panel_stub()
    panel.output_actions_group = QWidget(panel)
    panel.secondary_controls_group = QGroupBox("old title", panel)
    panel.pipeline_editor = type(
        "_BrokenPipelineEditor",
        (),
        {"retranslate_texts": lambda self: (_ for _ in ()).throw(RuntimeError("boom"))},
    )()

    monkeypatch.setattr(
        "screen_selector.cv.panel.translation.init_cv_tooltips",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("tooltip boom")),
    )
    monkeypatch.setattr(
        "screen_selector.cv.panel.translation.get_algo_mode_tooltips",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("algo boom")),
    )
    monkeypatch.setattr(
        "screen_selector.cv.panel.translation.get_segment_mode_tooltips",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("segment boom")),
    )

    retranslate_panel(panel)

    assert panel.apply_btn.text()
    assert panel.auto_recalculate_result_chk.text() == "Автопересчёт результата"
    assert panel.apply_now_btn.text() == "Запустить и сохранить"
    assert panel.secondary_controls_group.title() == "Сессия, экспорт и доп. действия"


def test_init_cv_tooltips_skips_broken_widget_without_crashing():
    panel = _build_panel_stub()
    panel.mode_box = _BrokenTooltipWidget()

    init_cv_tooltips(panel)

    assert panel.apply_btn.toolTip()


def test_help_button_resolves_body_and_chrome_from_active_translator(
    monkeypatch,
    qtbot,
):
    language = {"prefix": "first"}
    monkeypatch.setattr(
        "screen_selector.cv.panel.help.QCoreApplication.translate",
        lambda context, source, *_args: (
            f"{language['prefix']}:{context}:{source}"
        ),
    )
    parent = QWidget()
    qtbot.addWidget(parent)
    button = HelpButton(parent, "algo")
    button._show_help()
    dialog = parent._cv_help_dialog
    language["prefix"] = "second"
    retranslate_help_buttons(parent)
    button._show_help()

    assert button.toolTip() == "second:CVPanelHelp:Справка"
    assert button.accessibleName() == "second:CVPanelHelp:Справка"
    assert parent._cv_help_dialog is dialog
    assert dialog.parent() is parent
    assert dialog.windowTitle() == "second:CVPanelHelp:Справка"
    assert dialog.body.text().startswith("second:CVPanelHelp:")
    assert dialog.isVisible() and not dialog.isModal()
    actions = HelpButton(parent, "actions")
    actions._show_help()
    assert parent._cv_help_dialog is dialog
    assert dialog.help_key == "actions"
    qtbot.keyClick(dialog, Qt.Key.Key_Escape)
    assert not dialog.isVisible()
    button._show_help()
    assert parent._cv_help_dialog is dialog and dialog.isVisible()
    dialog.close()


def test_initialize_point_prompt_controls_builds_typed_provider_inventory():
    panel = _build_panel_stub()
    panel.mw = type("_MW", (), {"settings_manager": _SettingsStub()})()

    initialize_point_prompt_controls(panel)

    assert panel.point_prompt_method_box.findData("Point-Region-Grow") >= 0
    assert panel.point_prompt_scope_box.count() == 3
    assert panel.point_prompt_correction_operation_box.count() == 2
    assert panel.point_prompt_start_correction_btn.isEnabled() is False
    assert panel.point_prompt_publish_correction_btn.isEnabled() is False
    assert panel.point_prompt_apply_selected_btn.isEnabled() is False
    assert panel.point_prompt_candidate_controller.panel is panel


def test_point_prompt_catalog_refreshes_after_program_mode_transition():
    panel = _build_panel_stub()
    settings = _SettingsStub()
    panel.mw = type("_MW", (), {"settings_manager": settings})()
    initialize_point_prompt_controls(panel)

    assert panel.point_prompt_method_box.count() > 0

    settings._values["cv.app_mode"] = "industrial"
    settings._values["selector.app_mode"] = "industrial"
    panel.refresh_point_prompt_catalog()

    assert panel._point_prompt_catalog_mode == "industrial"
    # Catalog registration and authoring eligibility are separate: Industrial
    # retains generic mask providers, while the candidate control stays gated.
    assert panel.point_prompt_method_box.findData("Point-Region-Grow") >= 0
    assert not panel.point_prompt_enabled_chk.isEnabled()


def test_point_prompt_catalog_refresh_builds_its_inventory_once(monkeypatch):
    """The policy refresh that follows a catalog refresh reuses its inventory."""
    from screen_selector.cv.panel import point_prompt_controls

    panel = _build_panel_stub()
    panel.mw = type("_MW", (), {"settings_manager": _SettingsStub()})()
    initialize_point_prompt_controls(panel)
    built = []
    original = point_prompt_controls._point_prompt_inventory
    monkeypatch.setattr(point_prompt_controls, "_point_prompt_inventory",
                        lambda target: (built.append(target), original(target))[1])

    panel.refresh_point_prompt_catalog()
    assert len(built) == 1
    assert panel.point_prompt_method_box.findData("Point-Region-Grow") >= 0

    # A policy refresh on its own (a changed ROI source) still reads the inventory.
    panel.refresh_point_prompt_policy()
    assert len(built) == 2
