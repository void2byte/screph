"""Compact header and hover disclosure through actual pointer interaction."""
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QDockWidget, QMainWindow, QPushButton, QSizePolicy, QTabWidget, QVBoxLayout, QWidget

from screen_selector.cv.timeline.widget import CVAdvancedTimelineWidget


def test_hover_reflows_nested_dock_host(qtbot, monkeypatch, tmp_path):
    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.persistence.timeline_selection_state_path",
        lambda: tmp_path / "selection.json",
    )
    window = QMainWindow()
    qtbot.addWidget(window)
    window.setCentralWidget(QWidget(window))
    dock = QDockWidget(window)
    container = QWidget(dock)
    layout = QVBoxLayout(container)
    host = QWidget(container)
    host.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
    host_layout = QVBoxLayout(host)
    host_layout.setContentsMargins(0, 0, 0, 0)
    timeline = CVAdvancedTimelineWidget(parent=host)
    timeline.set_compact_mode(True)
    timeline.set_hover_expansion_enabled(True)
    host_layout.addWidget(timeline)
    layout.addWidget(host)
    tabs = QTabWidget(container)
    tabs.addTab(QWidget(tabs), "Capture")
    tabs.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
    layout.addWidget(tabs, 1)
    dock.setWidget(container)
    window.addDockWidget(Qt.BottomDockWidgetArea, dock)
    window.resize(1500, 800)
    window.show()
    qtbot.waitExposed(window)
    try:
        timeline.set_hover_expanded(False)
        qtbot.waitUntil(lambda: host.height() == timeline.height())
        idle = host.height()
        timeline.set_hover_expanded(True)
        qtbot.waitUntil(lambda: host.height() >= timeline.height())
        assert host.height() > idle
        assert host.geometry().bottom() < tabs.geometry().top()
        timeline.set_hover_expanded(False)
        qtbot.waitUntil(lambda: host.height() == idle)
    finally:
        timeline.cleanup()


def create_timeline(qtbot, monkeypatch, tmp_path):
    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.persistence.timeline_selection_state_path",
        lambda: tmp_path / "selection.json",
    )
    window = QWidget()
    qtbot.addWidget(window)
    layout = QVBoxLayout(window)
    timeline = CVAdvancedTimelineWidget(parent=window)
    timeline.set_compact_mode(True)
    timeline.set_hover_expansion_enabled(True)
    timeline.set_frame_count(74)
    timeline.set_current_frame(56)
    layout.addWidget(timeline)
    outside = QPushButton("outside", window)
    layout.addWidget(outside)
    layout.addStretch()
    window.resize(1530, 500)
    window.show()
    qtbot.waitExposed(window)
    qtbot.mouseMove(outside)
    qtbot.waitUntil(lambda: not timeline._hover_expanded)
    return window, timeline, outside


def test_hover_releases_tab_space_and_keeps_all_controls_above_preview(qtbot, monkeypatch, tmp_path):
    window, timeline, outside = create_timeline(qtbot, monkeypatch, tmp_path)
    try:
        idle_height = timeline.height()
        assert timeline.timeline_canvas.height() <= timeline.fontMetrics().height() + 8
        assert idle_height == timeline.timeline_canvas.geometry().bottom() + 1
        assert timeline.frame_badge.total_label.text() == "/ 74"
        assert timeline.frame_badge.frame_spin.value() == 57
        qtbot.mouseMove(timeline.timeline_canvas, QPoint(50, 3))
        qtbot.waitUntil(lambda: timeline._hover_expanded)
        qtbot.waitUntil(lambda: timeline.height() > idle_height)
        assert timeline.height() == timeline.timeline_canvas.geometry().bottom() + 1
        for control in (timeline.frame_badge, timeline.zoom_controls,
                        timeline.selection_toolbar, timeline.status_bar):
            assert timeline.header_bar.isAncestorOf(control)
            bottom = control.mapTo(timeline, control.rect().bottomLeft()).y()
            assert bottom < timeline.timeline_canvas.y()
        qtbot.mouseMove(timeline.frame_badge.frame_spin)
        assert timeline._hover_expanded
        qtbot.mouseMove(outside)
        qtbot.waitUntil(lambda: not timeline._hover_expanded)
        qtbot.waitUntil(lambda: timeline.height() == idle_height)
    finally:
        timeline.cleanup()


def test_brief_pointer_pass_does_not_expand_timeline(qtbot, monkeypatch, tmp_path):
    window, timeline, outside = create_timeline(qtbot, monkeypatch, tmp_path)
    try:
        idle_height = timeline.height()
        qtbot.mouseMove(timeline.timeline_canvas, QPoint(50, 3))
        qtbot.waitUntil(timeline._hover_expansion._expand_timer.isActive)
        qtbot.wait(150)
        assert not timeline._hover_expanded
        qtbot.mouseMove(outside)
        qtbot.wait(450)
        assert not timeline._hover_expanded
        assert timeline.height() == idle_height
        qtbot.mouseMove(timeline.timeline_canvas, QPoint(50, 3))
        qtbot.waitUntil(lambda: timeline._hover_expanded, timeout=1500)
    finally:
        timeline.cleanup()


def test_leave_does_not_close_timeline_while_its_popup_is_open(qtbot, monkeypatch, tmp_path):
    window, timeline, outside = create_timeline(qtbot, monkeypatch, tmp_path)
    menu = timeline.selection_toolbar.actions_button.menu()
    try:
        qtbot.mouseMove(timeline.selection_toolbar.actions_button)
        qtbot.waitUntil(lambda: timeline._hover_expanded)
        menu.popup(outside.mapToGlobal(QPoint(0, 0)))
        qtbot.waitUntil(menu.isVisible)
        qtbot.mouseMove(menu)
        timeline._hover_expansion._collapse_if_idle()
        assert timeline._hover_expanded
        menu.close()
        qtbot.mouseMove(outside)
        qtbot.waitUntil(lambda: not timeline._hover_expanded)
    finally:
        menu.close()
        timeline.cleanup()


def test_leave_keeps_drag_open_until_release(qtbot, monkeypatch, tmp_path):
    window, timeline, outside = create_timeline(qtbot, monkeypatch, tmp_path)
    try:
        qtbot.mouseMove(timeline.timeline_canvas, QPoint(50, 3))
        qtbot.waitUntil(lambda: timeline._hover_expanded)
        qtbot.waitUntil(lambda: outside.y() > timeline.geometry().bottom())
        qtbot.mousePress(timeline.timeline_canvas, Qt.LeftButton, pos=QPoint(60, 20))
        qtbot.mouseMove(outside)
        timeline._hover_expansion._collapse_if_idle()
        assert timeline._hover_expanded
        outside_position = timeline.timeline_canvas.mapFromGlobal(
            outside.mapToGlobal(outside.rect().center())
        )
        qtbot.mouseRelease(timeline.timeline_canvas, Qt.LeftButton, pos=outside_position)
        qtbot.mouseMove(outside)
        qtbot.waitUntil(lambda: not timeline._hover_expanded)
    finally:
        timeline.cleanup()
