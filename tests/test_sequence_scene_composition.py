"""Exercise the initial Qt form and its return after results and Canvas focus."""
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QLocale, QPoint, Qt
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QDockWidget, QLabel, QLineEdit, QListWidget, QMainWindow, QStyle,
    QStyleOptionFrame, QVBoxLayout, QWidget,
)

from application_test_lab.guided_tour.visibility import clipped_rect, input_point, reveal_target
from application_test_lab.journeys.agent_demo_presentation import DemoPresentation
from application_test_lab.program_overview.navigation import OverviewNavigation
from application_test_lab.sequence_scene_demo.composition import parameter_space, show_parameter, show_result
from application_test_lab.sequence_scene_demo.experiment import open_experiment_row, present_saved_evidence
from application_test_lab.sequence_scene_demo.gestures import click_plot_frame, enter_number
from application_test_lab.sequence_scene_demo.navigation import SequenceSceneNavigation
from application_test_lab.sequence_scene_demo import navigation as navigation_module
from application_test_lab.state_audit import StateAudit
from screen_selector.cv.sequences.application.view_model import SequenceWorkspaceViewModel
from screen_selector.cv.sequences.ui.workspace import SequenceWorkspace
from screen_selector.cv.temporal import TemporalProjectBinding
from screen_selector.selector.application.canvas.workspace.layer_controller import CanvasLayerController
from screen_selector.selector.persistence.sequence_experiment_artifacts import SelectorSequenceExperimentPersistenceAdapter
from screen_selector.selector.project_io.dialog import ProjectManagerDialog
from screen_selector.selector.project_io.history_store import ProjectHistoryStore
from screen_selector.selector.project_io.metadata_store import ProjectMetadataStore
from screen_selector.selector.project_io.table_model import ENTRY_ROLE
from tests.test_canvas_object_display_mode import canvas as canvas_fixture, _source
from tests.test_cv_sequence_editor_freshness import editor


@pytest.mark.parametrize("size", [(1536, 793), (1536, 1000)])
def test_result_canvas_parameter_and_saved_targets(qtbot, qapp, editor, monkeypatch, tmp_path, size):
    original_font = qapp.font()
    font_path = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/segoeui.ttf"
    if font_path.is_file():
        QFontDatabase.addApplicationFont(str(font_path))
    qapp.setFont(QFont("Segoe UI", 10))
    owner = canvas_fixture.__wrapped__(qtbot, monkeypatch, tmp_path / "canvas")
    canvas = owner.controller
    canvas.canvas_layer_controller = CanvasLayerController(
        canvas_view=canvas.view, canvas_controller=canvas, parent=owner.window)
    canvas.set_image_source(_source())
    project = tmp_path / "projects" / "project.json"
    assert canvas.save_project(str(project))
    editor.binding = TemporalProjectBinding(str(project), canvas._project_generation)
    persistence = SelectorSequenceExperimentPersistenceAdapter(canvas.data_manager,
        current_project_ref=lambda: canvas.current_project_file_path)
    model = SequenceWorkspaceViewModel(editor.registry.descriptors, editor.bridge,
        experiment_adapter=editor.experiment, experiment_persistence=persistence)
    workspace = SequenceWorkspace(context_adapter=editor.source, view_model=model,
                                  authoring_adapter=editor.authoring)
    # Mirror Selector's Capture playhead feedback. Starting at frame 0 must
    # refresh the scope anchor after a real result click, before reading frame 9.
    workspace.playhead_requested.connect(editor.manager.set_current_frame)
    editor.manager.current_frame_changed.connect(workspace.follow_playhead)
    # The shared editor fixture activates its standalone Video CV host. Wire
    # that same prepared handoff to the real inline panel, as Selector does.
    monkeypatch.setattr(editor.authoring, "_activate_cv_panel", workspace.inline_settings.show_for_handoff)
    window = QMainWindow()
    window.setLocale(QLocale("ru_RU"))
    qtbot.addWidget(window)
    canvas_target = QLabel("Canvas focus target", window)
    canvas_target.setAlignment(Qt.AlignmentFlag.AlignCenter)
    window.setCentralWidget(canvas_target)
    dock = window.capture_dock = QDockWidget("Capture", window)
    dock.setObjectName("capture_dock")
    shell = QWidget(dock)
    layout = QVBoxLayout(shell)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)
    header = QLabel("Component shell: space occupied by Capture controls", shell)
    header.setFixedHeight(103)
    layout.addWidget(header)
    layout.addWidget(workspace)
    dock.setWidget(shell)
    window.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, dock)
    window.resize(*size)
    window.show()
    window.resizeDocks([dock], [round(size[1] * .58)], Qt.Orientation.Vertical)
    workspace.refresh_from_host()

    def ready():
        snapshot = workspace.snapshot
        presentation = snapshot.presentation
        return (presentation is not None and presentation.status.value == "ready"
                and presentation.run_id == snapshot.selected_run_id
                and presentation.anchor_frame == snapshot.selection.timeline_frame_index)

    # Let the mounted inline editor and deferred layout reach their actual
    # sizes before taking the restoration snapshot.
    QTest.qWait(20)
    qtbot.waitUntil(lambda: not workspace._refresh_timer.isActive()
                   and not workspace._timeline_height_sync_timer.isActive()
                   and not workspace._presentation_inflight, timeout=15000)
    callbacks = []
    ex = SimpleNamespace(selector=window, parameters=dict(speed_percent=200,
        action_pause_percent=50, reduced_motion=True, show_hints=False, narration_enabled=False),
        audit=StateAudit(), defer=lambda callback: callbacks.append(callback),
        settle=lambda _: None, wait=lambda predicate, reason, timeout: (predicate, reason, timeout),
        cancel=lambda: None, final_evidence={}, output=tmp_path)
    ex.presentation = DemoPresentation(ex, window)
    ex.set_host = ex.presentation.set_host

    def screenshot(name):
        # Component execution shortens action pauses; let real cursor feedback
        # finish before judging the label/value pixels in its screenshot.
        QTest.qWait(round(max(ex.presentation.timing.click_pulse,
                             ex.presentation.timing.highlight_transition) * 1000) + 20)
        path = tmp_path / (name + ".png")
        assert window.grab().save(str(path))
        return str(path)

    ex.screenshot = screenshot
    window.nav_list = QListWidget()
    qtbot.addWidget(window.nav_list)
    window.nav_list.addItem("Probe")
    window.nav_list.setCurrentRow(0)
    window.learning_workspace = SimpleNamespace(active=False)
    window.screen_capture_widget = SimpleNamespace(get_current_frame_number=editor.manager.get_current_frame_number)
    nav = OverviewNavigation.__new__(OverviewNavigation)
    nav.ex, nav.selector, nav.workspace, nav.main_window = ex, window, workspace, window
    nav.host = editor.video
    nav.frozen = editor.capture.freeze_range(0, 12)
    nav.project_path = project.resolve()
    nav._owned_windows, nav._window_state, nav._tab_state = [], {}, {}
    nav._help_mode_state = {}
    nav._scroll_state, nav._splitter_state = {}, {}
    nav._selector_state = window.saveState()
    nav._main_nav_row, nav._learning_active, nav._tools_expanded = 0, False, None
    ex.defer(nav.close)
    # The lesson never changes top-level geometry; avoid the offscreen display's
    # unrelated 800px restoreGeometry clamp while testing actual dock cleanup.

    def drive(flow):
        for wait in flow:
            if isinstance(wait, tuple):
                predicate, _reason, timeout = wait
                qtbot.waitUntil(predicate, timeout=round(timeout * 1000))
            else:
                QTest.qWait(1)
                qapp.processEvents()

    def state():
        return dict(dock_height=dock.height(),
            splitters={widget.objectName(): widget.sizes() for widget in nav._splitter_state},
            scrolls={str(i): [area.horizontalScrollBar().value(), area.verticalScrollBar().value()]
                     for i, area in enumerate(nav._scroll_state)},
            number_widths={name: [spin.minimumWidth(), spin.maximumWidth(), spin.width()]
                for name in ("threshold", "minimum_gap")
                if (control := editor.video.sequence_parameter_widget(name)) is not None
                for spin in (control.primary_widget(),)})

    def visible(widget, host=window, *, allow_disabled=False):
        rectangle = clipped_rect(widget, host, allow_disabled=allow_disabled)
        assert rectangle.contains(widget.rect()), (widget.objectName(), rectangle, widget.rect())
        input_point(widget, host, allow_disabled=allow_disabled)
        return dict(name=widget.objectName(), size=[widget.width(), widget.height()],
                    position=list(widget.mapTo(host, QPoint()).toTuple()), fully_visible=True)

    def number_geometry(name):
        control = editor.video.sequence_parameter_widget(name)
        spin = control.primary_widget()
        field = spin.findChild(QLineEdit)
        option = QStyleOptionFrame()
        field.initStyleOption(option)
        text_rect = field.style().subElementRect(QStyle.SubElement.SE_LineEditContents, option, field)
        margins = field.textMargins()
        # Measure the actual editor style plus QLineEdit's two pixels on each
        # side. The lesson must leave the owner's sizing and precision intact.
        available = text_rect.width() - margins.left() - margins.right() - 4
        width = field.fontMetrics().horizontalAdvance(field.displayText())
        return dict(text=field.text(), display_text=field.displayText(),
            text_width=width, available_width=available,
            text_fully_fits=width <= available, locale=spin.locale().name(),
            control_class=type(control).__name__, control_module=type(control).__module__,
            spin_class=spin.metaObject().className(), field_class=field.metaObject().className(),
            minimum_width=spin.minimumWidth(), maximum_width=spin.maximumWidth(), width=spin.width(),
            size_hint=list(spin.sizeHint().toTuple()), field_rect=list(field.rect().getRect()),
            field_contents_rect=list(field.contentsRect().getRect()),
            editor_text_rect=list(text_rect.getRect()), style=field.style().objectName(),
            text_margins=[margins.left(), margins.top(), margins.right(), margins.bottom()],
            cursor_position=field.cursorPosition(), font=field.font().toString(),
            font_family=field.font().family(), font_point_size=field.font().pointSizeF())

    def accept_numbers(stage, gap):
        rows = {name: number_geometry(name) for name in ("threshold", "minimum_gap")}
        receipt[stage] = rows
        for name, row in rows.items():
            assert row["text_fully_fits"], row
            field = editor.video.sequence_parameter_widget(name).primary_widget().findChild(QLineEdit)
            receipt["targets"][stage + "_" + name] = visible(field)
        assert rows["threshold"]["text"] == rows["threshold"]["display_text"] == "0,350000"
        assert rows["minimum_gap"]["text"] == rows["minimum_gap"]["display_text"] == str(gap)

    original_library = canvas.data_manager.get_current_sequence_experiment_library_state()
    original_frame = workspace.snapshot.selection.timeline_frame_index
    viewport_before = workspace.content_scroll.viewport().height()
    if size[1] == 793:
        assert 315 <= viewport_before <= 350, viewport_before
    receipt = dict(window_size=list(size), viewport_before=viewport_before, platform="offscreen",
                   live_application=False, targets={})
    before = original_configuration = None

    def initial_parameter_space(current_nav, control):
        nonlocal before, original_configuration
        assert control.objectName() == "sequence_parameter_threshold"
        assert workspace.snapshot.runs == ()
        QTest.qWait(20)
        nav._remember_tabs(window)
        nav._remember_scrolls(window)
        nav._remember_splitters(window)
        before = state()
        receipt["before"] = before
        original_configuration = editor.video.sequence_configuration()
        field = control.primary_widget().findChild(QLineEdit)
        receipt["initial_form_before"] = dict(panel_height=workspace.inline_settings.height(),
            scroll_viewport=list(clipped_rect(workspace.inline_settings.editor_scroll.viewport(), window).getRect()),
            field_visible=list(clipped_rect(field, window).getRect()), runs=0)
        receipt["initial_numbers_before"] = {name: number_geometry(name) for name in ("threshold", "minimum_gap")}
        ex.screenshot("initial-form-before")
        form = control.parentWidget()
        assert not clipped_rect(form, window).contains(form.rect())
        yield from parameter_space(current_nav, control)
        receipt["targets"]["initial_form"] = visible(form)
        for name in ("threshold", "minimum_gap"):
            widget = editor.video.sequence_parameter_widget(name)
            receipt["targets"]["initial_label_" + name] = visible(form.layout().labelForField(widget))
            receipt["targets"]["initial_field_" + name] = visible(widget.primary_widget().findChild(QLineEdit))

    monkeypatch.setattr(navigation_module, "parameter_space", initial_parameter_space)
    try:
        drive(SequenceSceneNavigation.configure(nav))
        expected_a = {**original_configuration, "params": {**original_configuration["params"],
                                                          "threshold": .35, "minimum_gap": 8}}
        assert editor.video.sequence_configuration() == expected_a
        threshold = editor.video.sequence_parameter_widget("threshold").primary_widget()
        assert "," in threshold.textFromValue(.35)
        receipt["initial_configuration"] = editor.video.sequence_configuration()
        receipt["initial_threshold_text"] = threshold.text()
        accept_numbers("initial_numbers", 8)
        assert workspace.snapshot.runs == ()
        editor.context = workspace.snapshot.context
        a = editor.run()
        workspace.refresh_from_host()
        workspace.select_run(a)
        workspace.set_baseline_run(a)
        workspace.presentation_tabs.setCurrentIndex(1)
        qtbot.waitUntil(ready, timeout=15000)
        drive(show_result(nav, workspace.result_viewport_table, "A-table"))
        receipt["targets"]["frame_table"] = visible(workspace.result_viewport_table)
        ex.screenshot("frame-table-a")
        drive(show_result(nav, workspace.typed_output_plot, "A"))
        drive(click_plot_frame(ex, workspace.typed_output_plot, 9))
        qtbot.waitUntil(lambda: ready() and workspace.snapshot.selection.timeline_frame_index == 9)
        drive(ex.presentation.point(canvas_target))
        assert dock.height() == before["dock_height"]
        control = editor.video.sequence_parameter_widget("minimum_gap")
        field = control.primary_widget().findChild(QLineEdit)
        form = control.parentWidget()
        label = form.layout().labelForField(control)
        # Reproduce native05 with the unchanged visibility guard first.
        assert workspace.inline_settings.height() == 80
        with pytest.raises(RuntimeError, match="qt_spinbox_lineedit"):
            drive(reveal_target(ex.presentation, field))
        assert control.value() == 8
        configuration_before = editor.video.sequence_configuration()
        drive(parameter_space(nav, control))
        for key, widget in (("parameter_form", form), ("parameter_label", label), ("parameter_field", field)):
            receipt["targets"][key] = visible(widget)
        drive(enter_number(ex, control, 3))
        expected = {**configuration_before, "params": {**configuration_before["params"], "minimum_gap": 3}}
        assert editor.video.sequence_configuration() == expected
        assert field.text() == control.primary_widget().textFromValue(3)
        receipt["candidate_configuration"] = editor.video.sequence_configuration()
        drive(show_parameter(nav, control, "parameter-b"))
        accept_numbers("candidate_numbers", 3)
        editor.context = workspace.snapshot.context
        b = editor.run()
        workspace.refresh_from_host()
        workspace.select_run(b)
        qtbot.waitUntil(ready, timeout=15000)
        drive(show_result(nav, workspace.typed_output_plot, "B"))
        # The lesson explicitly picks frame 9 again after B. A fresh provider
        # starts at frame 0, unlike the fixture's former pre-created A run.
        drive(click_plot_frame(ex, workspace.typed_output_plot, 9))
        qtbot.waitUntil(lambda: ready() and workspace.snapshot.selection.timeline_frame_index == 9)
        drive(ex.presentation.point(canvas_target))
        drive(SequenceSceneNavigation.result_tab(nav, 3))
        qtbot.waitUntil(lambda: workspace.snapshot.sample_comparison is not None
                       and workspace.snapshot.sample_comparison.status.value == "ready"
                       and workspace.snapshot.sample_comparison.anchor_frame == 9
                       and workspace.snapshot.sample_comparison.candidate_run_id == b, timeout=15000)
        comparison = workspace.snapshot.sample_comparison
        receipt["run_ids"] = dict(A=a, B=b)
        receipt["comparison_frame"] = workspace.snapshot.selection.timeline_frame_index
        boundary = next(value for value in comparison.values if value.column.path == "boundary")
        assert boundary.baseline_value is False and boundary.candidate_value is True
        receipt["comparison_preflight"] = dict(view_kind=comparison.view_kind.value,
            lesson_table_visible=workspace.compare_sample_table.isVisible(),
            boundary_values=[boundary.baseline_value, boundary.candidate_value],
            table_rows=workspace.compare_sample_table.rowCount())
        assert workspace.compare_sample_table.isVisible()
        drive(show_result(nav, workspace.compare_sample_table, "ab-values"))
        receipt["targets"]["comparison_values"] = visible(workspace.compare_sample_table)
        boundary_row = next(index for index, value in enumerate(comparison.values)
                            if value.column.path == "boundary")
        assert tuple(workspace.compare_sample_table.item(boundary_row, column).text()
                     for column in (2, 3, 4)) == (workspace.tr("нет"), workspace.tr("да"), "—")
        ex.screenshot("compare")
        drive(ex.presentation.point(workspace.save_experiment_button))
        receipt["targets"]["save_experiment"] = visible(workspace.save_experiment_button)
        ex.screenshot("save-experiment")
        drive(ex.presentation.click(workspace.save_experiment_button))
        qtbot.waitUntil(lambda: len(workspace.snapshot.experiment_library.experiments) == 1)
        manifest = workspace.snapshot.experiment_library.experiments[0]
        drive(ex.presentation.point(workspace.clear_baseline_button))
        receipt["targets"]["clear_comparison"] = visible(workspace.clear_baseline_button)
        drive(ex.presentation.click(workspace.clear_baseline_button))
        drive(open_experiment_row(nav, manifest.experiment_id))
        assert workspace.snapshot.experiment_read.status.value == "ready"
        receipt["read_request"] = ex.final_evidence["sequence_experiment_read_request"]
        drive(present_saved_evidence(nav))
        receipt["parameter_value"] = control.value()
        receipt["composition"] = ex.final_evidence["sequence_scene_composition"]
        # Geometry preflight of the real project manager. The full lesson's
        # toolbar Save/Open and new project generation remain native checks.
        assert canvas.save_project(str(project))
        manager = ProjectManagerDialog(default_project_dir=str(project.parent),
            history_store=ProjectHistoryStore(tmp_path / "history.json"),
            metadata_store=ProjectMetadataStore(tmp_path / "metadata.json"), parent=window)
        qtbot.addWidget(manager)
        manager.set_operation_handlers(open_project=canvas.load_project, save_project=canvas.save_project)
        manager.show()
        ex.set_host(manager)
        try:
            # A verified nonempty experiment library must make the actual
            # project available in Projects, without annotation placeholders.
            tree = manager.projects_tree
            qtbot.waitUntil(lambda: tree.model().rowCount() > 0, timeout=15000)
            matches = [tree.model().index(row, 0) for row in range(tree.model().rowCount())
                       if (entry := tree.model().index(row, 0).data(ENTRY_ROLE)) is not None
                       and entry.open_path and Path(entry.open_path).resolve() == project.resolve()]
            assert len(matches) == 1
            index = matches[0]
            tab = manager.tabs.indexOf(tree)
            drive(ex.presentation.click(manager.tabs.tabBar(),
                position=lambda: manager.tabs.tabBar().tabRect(tab).center()))
            tree.scrollTo(index)
            point = tree.visualRect(index).center()
            drive(ex.presentation.click(tree.viewport(), position=lambda: point))
            selected = tree.currentIndex().data(ENTRY_ROLE)
            assert manager.tabs.currentWidget() is manager.projects_tree
            assert selected.open_path and Path(selected.open_path).resolve() == project.resolve()
            assert selected.can_open and not selected.is_problem
            assert selected.domain_item_count == 0 and selected.sequence_experiments_count == 1
            receipt["targets"]["project_manager_tree"] = visible(tree.viewport(), manager)
            receipt["project_manager"] = dict(category=manager.tabs.tabText(manager.tabs.currentIndex()),
                issue=selected.issue, project=selected.path, open_path=selected.open_path,
                can_open=selected.can_open, open_enabled=manager.open_btn.isEnabled(), open_invoked=False,
                sequence_experiments_count=selected.sequence_experiments_count,
                domain_item_count=selected.domain_item_count)
            drive(ex.presentation.point(manager.open_btn))
            receipt["targets"]["project_manager_open"] = visible(manager.open_btn, manager)
            assert manager.grab().save(str(tmp_path / "project-manager.png"))
            assert manager.open_btn.isEnabled(), receipt["project_manager"]
        finally:
            manager.close()
            ex.set_host(window)
    except Exception as error:
        receipt["error"] = str(error)
        ex.screenshot("component-failure")
        raise
    finally:
        # Restore fixture-owned data surfaces before testing the shared
        # presentation cleanup, just as the lesson restores its owners first.
        workspace.experiment_read_clear_button.click()
        canvas.data_manager.set_current_sequence_experiment_library_state(**original_library)
        if original_configuration is not None:
            editor.video.configure_sequence(patch=original_configuration["params"])
        workspace.refresh_from_host()
        workspace.clear_baseline()
        workspace.navigate_frame(original_frame)
        # Let Capture's queued context refresh finish before clearing selection;
        # a refresh legitimately selects the most recent run from history.
        QTest.qWait(20)
        qtbot.waitUntil(lambda: not workspace._refresh_timer.isActive()
                       and not workspace._timeline_height_sync_timer.isActive()
                       and not workspace._presentation_inflight, timeout=15000)
        workspace.select_run("")
        QTest.qWait(20)
        assert workspace.snapshot.selected_run_id == ""
        for callback in reversed(callbacks):
            callback()
        QTest.qWait(20)
        receipt["after"] = state()
        receipt["restored"] = before == receipt["after"]
        (tmp_path / "composition-transition.json").write_text(
            json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
        window.close()
        workspace.playhead_requested.disconnect(editor.manager.set_current_frame)
        editor.manager.current_frame_changed.disconnect(workspace.follow_playhead)
        workspace.close()
        qapp.setFont(original_font)
    assert receipt["restored"], receipt
