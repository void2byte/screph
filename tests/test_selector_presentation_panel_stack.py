from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import threading

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QTabWidget, QVBoxLayout, QWidget

from screen_selector.cv.async_ops.scheduler import CVExecutionScheduler
from screen_selector.cv.panel.constants import MODE_KEY_ROLE, UI_MODE_SINGLE_METHOD
from screen_selector.selector.application.canvas.presentations.controller import (CanvasPresentationController)
from screen_selector.selector.application.presentation_processing_controller import (
    PresentationProcessingController,
)
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.canvas_presentation import CanvasPresentationSpec
from screen_selector.selector.ui.image_inspection.presentation_processing_stack import (
    PresentationProcessingStack,
)
from screen_selector.selector.ui.image_inspection.analysis_widget import (
    ImageAnalysisWidget,
)


class _Settings:
    def get_all_settings(self):
        return {}


class _Main(QWidget):
    def __init__(self):
        super().__init__()
        self.settings_manager = _Settings()


class _Canonical(QObject):
    source_image_changed = Signal(object)

    def __init__(self):
        super().__init__()
        image = QImage(12, 9, QImage.Format.Format_RGBA8888)
        image.fill(QColor(15, 25, 35))
        self.image_source = CanvasImageSource.from_qimage(image, source_ref="panel-fixture")
        self.source_revision = 2
        self.context_revision = 4


class _Pane(QObject):
    presentation_selected = Signal(str)
    configure_cv_requested = Signal(str)

    def __init__(self, pane_id):
        super().__init__()
        self.pane_id = pane_id
        self.canvas_view = SimpleNamespace(apply_presentation_frame=lambda frame: None)
        self.processing_enabled = False

    def set_presentation_processing_enabled(self, enabled):
        self.processing_enabled = bool(enabled)

    def set_presentation_status(self, _status):
        pass

    def set_presentation_choices(self, _choices, _current):
        pass

    def set_current_presentation(self, _current):
        pass

    def set_status_badges(self, _badges, _issues):
        pass


class _Workspace(QObject):
    pane_added = Signal(object)
    pane_removed = Signal(str)
    active_pane_changed = Signal(object)
    PRIMARY_PANE_ID = "primary"

    def __init__(self):
        super().__init__()
        self._panes = {name: _Pane(name) for name in ("primary", "view_b")}
        self._active = self._panes["primary"]

    def panes(self):
        return tuple(self._panes.values())

    def pane(self, pane_id):
        return self._panes.get(pane_id)

    def active_pane(self):
        return self._active

    def activate_pane(self, pane_id):
        self._active = self._panes[pane_id]
        self.active_pane_changed.emit(self._active)
        return True

    def set_single_layout(self):
        pass


def _fixture(qtbot):
    main = _Main()
    qtbot.addWidget(main)
    analysis = ImageAnalysisWidget(main)
    main.image_analysis_widget = analysis
    main.capture_tabs = QTabWidget(main)
    main.capture_tabs.addTab(QWidget(main.capture_tabs), "Other")
    main.capture_tabs.addTab(analysis, "Image analysis")
    main.capture_dock = QWidget(main)
    main.capture_dock.hide()
    canonical = _Canonical()
    workspace = _Workspace()
    presentations = CanvasPresentationController(
        canvas_controller=canonical,
        workspace=workspace,
    )
    processing = PresentationProcessingController(
        canvas_controller=canonical,
        presentation_controller=presentations,
    )
    scheduler = CVExecutionScheduler(main)
    stack = PresentationProcessingStack(
        main_window=main,
        workspace=workspace,
        presentation_controller=presentations,
        processing_controller=processing,
        scheduler=scheduler,
        parent=analysis,
    )
    qtbot.addWidget(stack)
    return main, workspace, presentations, processing, scheduler, stack


def test_configure_source_creates_identity_working_copy_and_role_limited_panel(qtbot):
    _main, workspace, presentations, _processing, scheduler, stack = _fixture(qtbot)
    stack.configure_pane("primary")
    presentation_id = presentations.assignment("primary")
    panel = stack.panel_for(presentation_id)

    assert presentation_id.startswith("processed-")
    assert panel is not None
    assert panel.apply_to_full_image_chk.isChecked()
    assert not panel.apply_to_full_image_chk.isEnabled()
    assert panel.apply_btn.text() == "Обновить"
    assert panel.apply_btn.isEnabled()
    assert panel.apply_btn.property("class") == "accent"
    assert "#3b82f6" in panel.apply_btn.styleSheet()
    assert "настройки обработки" in panel.apply_btn.toolTip()
    available_methods = {
        panel.single_method_box.itemData(index, MODE_KEY_ROLE)
        for index in range(panel.single_method_box.count())
    }
    assert {
        "Edges",
        "Color",
        "Color-KMeans",
        "Seg-GrabCut",
        "Seg-Watershed",
        "Seg-Superpixels",
        "Seg-YOLO",
        "OmniParser",
        "Text / OCR",
        "Hough-Lines",
        "Hough-Circles",
        "MSER",
        "Connected-Components",
        "Contours",
        "AdaptiveThreshold",
        "Shape-Analyze",
        "Line-Rect-Layout",
        "UI-Layout-Local",
        "SAM-Mobile",
        "SAM-Fast",
        "SAM-Efficient",
    } <= available_methods
    assert {
        "Template-Match",
        "Point-Region-Grow",
        "Feature-Match",
        "Before-After-Diff",
        "Align-To-Reference",
        "Target-Track-KLT",
        "Visual-ReID",
    }.isdisjoint(available_methods)
    assert not hasattr(panel, "auto_recalculate_result_chk")
    assert panel.property("compactPresentationEditor") is True
    assert panel.apply_to_full_image_chk.isHidden()
    assert panel.preview.isHidden()
    assert panel.metrics_label.isHidden()
    assert " · Готово" in stack.status_label.text()
    assert panel.reset_btn.text() == ""
    assert panel.reset_btn.icon().isNull() is False
    assert all(pane.processing_enabled for pane in workspace.panes())
    scheduler.shutdown()


def test_history_registration_failure_does_not_hide_presentation_cv_editor(qtbot):
    main, _workspace, presentations, _processing, scheduler, stack = _fixture(qtbot)

    def reject_history(*_args, **_kwargs):
        raise TypeError("unsupported snapshot value")

    main._register_presentation_history = reject_history

    panel = stack.configure_pane("primary")
    presentation_id = presentations.assignment("primary")

    assert panel is not None
    assert stack.panel_for(presentation_id) is panel
    assert stack.stack.indexOf(panel) >= 0
    scheduler.shutdown()


def test_apply_button_explains_when_source_change_blocks_processing(qtbot, caplog):
    _main, _workspace, presentations, processing, scheduler, stack = _fixture(qtbot)
    stack.configure_pane("primary")
    presentation_id = presentations.assignment("primary")
    panel = stack.panel_for(presentation_id)
    canonical = processing._canvas_controller

    with caplog.at_level("INFO"):
        canonical.source_revision += 1
        canonical.source_image_changed.emit(canonical.image_source)

    assert not panel.apply_btn.isEnabled()
    assert panel.apply_btn.property("class") == ""
    assert "исходное изображение изменилось" in panel.apply_btn.toolTip()
    assert "presentation_stale" in panel.apply_btn.toolTip()
    assert "blocker=presentation_stale" in caplog.text
    scheduler.shutdown()


def test_display_transform_pane_can_create_cv_copy_from_canonical_source(qtbot):
    _main, _workspace, presentations, processing, scheduler, stack = _fixture(qtbot)
    canonical = processing._canvas_controller
    display = CanvasPresentationSpec(
        presentation_id="display-a",
        kind="display_transform",
        label="Display A",
        canonical_source_ref=canonical.image_source.source_ref,
        source_revision=canonical.source_revision,
        context_revision=canonical.context_revision,
        display_options={"channel": "gray", "low": 20, "high": 210},
    )
    presentations.register(display)
    assert presentations.assign("primary", display.presentation_id).ok

    assert stack.can_configure_pane("primary")
    panel = stack.configure_pane("primary")

    working_id = presentations.assignment("primary")
    state = processing.processing_state(working_id)
    assert panel is stack.panel_for(working_id)
    assert working_id.startswith("processed-")
    assert state.input_presentation_id == presentations.SOURCE_PRESENTATION_ID
    assert panel.apply_btn.isEnabled()
    scheduler.shutdown()


def test_duplicate_pane_configure_stays_in_place_without_revealing_analysis_tabs(qtbot):
    main, workspace, presentations, _processing, scheduler, stack = _fixture(qtbot)
    assert presentations.assign("view_b", "source").ok
    main.capture_tabs.setCurrentIndex(0)
    main.image_analysis_widget.tabs.setCurrentIndex(0)

    workspace.pane("view_b").configure_cv_requested.emit("view_b")

    presentation_id = presentations.assignment("view_b")
    panel = stack.panel_for(presentation_id)
    assert presentation_id.startswith("processed-")
    assert panel is not None
    assert workspace.active_pane().pane_id == "view_b"
    assert stack.stack.currentWidget() is panel
    assert main.image_analysis_widget.tabs.currentWidget() is not stack
    assert main.capture_tabs.currentIndex() == 0
    assert main.capture_dock.isHidden()
    scheduler.shutdown()


def test_processing_editor_mounts_in_settings_host_and_returns_to_parking_stack(qtbot):
    _main, workspace, presentations, _processing, scheduler, stack = _fixture(qtbot)
    stack.configure_pane("primary")
    presentation_id = presentations.assignment("primary")
    panel = stack.panel_for(presentation_id)
    host = QWidget()
    QVBoxLayout(host)
    qtbot.addWidget(host)

    mounted = stack.mount_editor_for_pane("primary", host)

    assert mounted is panel
    assert panel.parentWidget() is host
    assert host.layout().indexOf(panel) >= 0

    stack.release_editor_host(host)

    assert panel.parentWidget() is stack.stack
    assert stack.stack.indexOf(panel) >= 0
    scheduler.shutdown()


def test_processing_is_not_registered_as_a_bottom_analysis_tab():
    setup_source = Path(
        "screen_selector/selector/ui/shell/main_window_setup.py"
    ).read_text(encoding="utf-8")
    analysis_source = Path(
        "screen_selector/selector/ui/image_inspection/analysis_widget.py"
    ).read_text(encoding="utf-8")

    assert "set_presentation_processing_widget" not in setup_source
    assert "Обработка представления" not in analysis_source
    assert "main_window.presentation_processing_stack.hide()" in setup_source


def test_same_working_presentation_in_two_panes_reuses_one_panel_instance(qtbot):
    _main, workspace, presentations, _processing, scheduler, stack = _fixture(qtbot)
    stack.configure_pane("primary")
    presentation_id = presentations.assignment("primary")
    first = stack.panel_for(presentation_id)

    assert presentations.assign("view_b", presentation_id).ok
    workspace.activate_pane("view_b")

    assert stack.panel_for(presentation_id) is first
    assert stack.stack.currentWidget() is first
    assert len(stack._panels) == 1
    scheduler.shutdown()


def test_two_working_presentations_keep_draft_state_isolated(qtbot):
    _main, workspace, presentations, processing, scheduler, stack = _fixture(qtbot)
    stack.configure_pane("primary")
    first_id = presentations.assignment("primary")
    first_panel = stack.panel_for(first_id)

    presentations.assign("view_b", "source")
    stack.configure_pane("view_b")
    second_id = presentations.assignment("view_b")
    second_panel = stack.panel_for(second_id)
    first_panel.context_ports.state.save(
        {"ui_mode": "single_method", "method_params": {"Edges": {"threshold1": 51}}}
    )

    assert first_id != second_id
    assert first_panel is not second_panel
    assert processing.processing_state(first_id).draft_recipe["method_params"]
    assert "method_params" not in processing.processing_state(second_id).draft_recipe
    scheduler.shutdown()


def test_panel_update_publishes_processed_material_through_shared_scheduler(qtbot):
    _main, _workspace, presentations, processing, scheduler, stack = _fixture(qtbot)
    stack.configure_pane("primary")
    presentation_id = presentations.assignment("primary")
    panel = stack.panel_for(presentation_id)
    initial_revision = processing.processing_state(
        presentation_id
    ).applied_pipeline_revision

    panel.mode_box.setCurrentIndex(
        panel.mode_box.findData(UI_MODE_SINGLE_METHOD, MODE_KEY_ROLE)
    )
    panel.single_method_box.setCurrentIndex(
        panel.single_method_box.findData("Edges", MODE_KEY_ROLE)
    )
    panel.apply_btn.click()

    qtbot.waitUntil(
        lambda: processing.processing_state(
            presentation_id
        ).applied_pipeline_revision
        > initial_revision,
        timeout=5000,
    )
    state = processing.processing_state(presentation_id)
    frame = presentations.frame(presentation_id)
    assert state.last_applied_recipe["recipe_hash"] == frame.execution_recipe_hash
    assert frame.material_kind == "mask"
    qtbot.waitUntil(lambda: not panel.context_ports.jobs.is_running, timeout=5000)
    qtbot.waitUntil(
        lambda: panel.apply_btn.isEnabled()
        and panel.apply_btn.property("class") == "accent",
        timeout=2000,
    )
    scheduler.shutdown()


def test_full_image_watershed_segmentation_publishes_mask(qtbot):
    _main, _workspace, presentations, processing, scheduler, stack = _fixture(qtbot)
    stack.configure_pane("primary")
    presentation_id = presentations.assignment("primary")
    panel = stack.panel_for(presentation_id)
    initial_revision = processing.processing_state(
        presentation_id
    ).applied_pipeline_revision
    panel.mode_box.setCurrentIndex(
        panel.mode_box.findData(UI_MODE_SINGLE_METHOD, MODE_KEY_ROLE)
    )
    method_index = panel.single_method_box.findData(
        "Seg-Watershed",
        MODE_KEY_ROLE,
    )
    assert method_index >= 0
    panel.single_method_box.setCurrentIndex(method_index)

    panel.apply_btn.click()

    qtbot.waitUntil(
        lambda: processing.processing_state(
            presentation_id
        ).applied_pipeline_revision
        > initial_revision,
        timeout=5000,
    )
    qtbot.waitUntil(lambda: not panel.context_ports.jobs.is_running, timeout=5000)
    frame = presentations.frame(presentation_id)
    assert frame.material_kind == "mask"
    assert frame.material_payload.shape == (9, 12)
    assert panel.apply_btn.isEnabled()
    scheduler.shutdown()


def test_rejected_worker_result_does_not_leave_processing_queued(qtbot, monkeypatch):
    _main, _workspace, presentations, processing, scheduler, stack = _fixture(qtbot)
    stack.configure_pane("primary")
    presentation_id = presentations.assignment("primary")
    processing.mark_queued(presentation_id, "rejected-job")
    monkeypatch.setattr(processing, "accept_worker_result", lambda *_args: False)

    stack._accept_result(presentation_id, object())

    state = processing.processing_state(presentation_id)
    assert state.status.value == "error"
    assert state.active_job_id == ""
    assert state.issues[0].code == "presentation_job_failed"
    scheduler.shutdown()


def test_unassigned_unpinned_working_presentation_is_removed(qtbot):
    _main, _workspace, presentations, _processing, scheduler, stack = _fixture(qtbot)
    stack.configure_pane("primary")
    presentation_id = presentations.assignment("primary")
    assert stack.panel_for(presentation_id) is not None

    assert presentations.assign("primary", "source").ok
    qtbot.waitUntil(lambda: presentations.spec(presentation_id) is None, timeout=2000)
    assert stack.panel_for(presentation_id) is None
    scheduler.shutdown()


def test_close_owner_during_job_cancels_without_late_publication(monkeypatch, qtbot):
    from screen_selector.cv.async_ops import scheduler as scheduler_module

    original_execute = scheduler_module.execute_cv_apply_request
    entered = threading.Event()
    release = threading.Event()

    def execute(job_request, token, request):
        entered.set()
        release.wait(timeout=2)
        return original_execute(job_request, token, request)

    monkeypatch.setattr(scheduler_module, "execute_cv_apply_request", execute)
    _main, _workspace, presentations, _processing, scheduler, stack = _fixture(qtbot)
    stack.configure_pane("primary")
    presentation_id = presentations.assignment("primary")
    panel = stack.panel_for(presentation_id)
    panel.mode_box.setCurrentIndex(
        panel.mode_box.findData(UI_MODE_SINGLE_METHOD, MODE_KEY_ROLE)
    )
    panel.single_method_box.setCurrentIndex(
        panel.single_method_box.findData("Edges", MODE_KEY_ROLE)
    )
    panel.apply_btn.click()
    assert entered.wait(timeout=2)

    assert presentations.assign("primary", "source").ok
    qtbot.waitUntil(lambda: presentations.spec(presentation_id) is None, timeout=2000)
    release.set()
    qtbot.waitUntil(lambda: not panel._cv_apply_jobs.is_running, timeout=5000)
    assert panel._cv_shutdown is True
    scheduler.shutdown()
