from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDockWidget,
    QMainWindow,
    QSizePolicy,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from screen_selector.selector.ui.shell.sequence_dock_tab import (
    install_sequence_dock_tab,
)
from screen_selector.selector.ui.shell.capture_tabs_translation import (
    retranslate_capture_tabs,
)


class _SequenceWorkspace(QWidget):
    def __init__(self):
        super().__init__()
        self.refresh_calls = 0
        self.canvas_enabled_calls = []
        self.timeline_presentation_host = QWidget(self)
        QVBoxLayout(self.timeline_presentation_host)

    def schedule_refresh_from_host(self):
        self.refresh_calls += 1

    def set_canvas_presentation_enabled(self, enabled):
        self.canvas_enabled_calls.append(bool(enabled))


class _CaptureWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.timeline_mounts = []
        self.timeline_releases = []
        self.timeline_host = None
        self.timeline_state = {"current_frame": 8, "total_frames": 42}

    def mount_timeline_presentation(self, host):
        self.timeline_mounts.append(host)
        self.timeline_host = host
        return self

    def release_timeline_presentation(self, host):
        self.timeline_releases.append(host)
        if self.timeline_host is host:
            self.timeline_host = None


class _RecordingMainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.layout_mutations = []

    def addDockWidget(self, *args):
        self.layout_mutations.append(("addDockWidget", args))
        return super().addDockWidget(*args)

    def resizeDocks(self, *args):
        self.layout_mutations.append(("resizeDocks", args))
        return super().resizeDocks(*args)

    def saveState(self, *args):
        self.layout_mutations.append(("saveState", args))
        return super().saveState(*args)

    def restoreState(self, *args):
        self.layout_mutations.append(("restoreState", args))
        return super().restoreState(*args)


def _layout_window(qtbot):
    window = _RecordingMainWindow()
    qtbot.addWidget(window)
    central = QWidget(window)
    window.setCentralWidget(central)
    window.program_mode = "industrial"

    window.capture_dock = QDockWidget("capture_dock", window)
    window.capture_dock.setObjectName("capture_dock")
    window.capture_dock.setAllowedAreas(
        Qt.DockWidgetArea.BottomDockWidgetArea
        | Qt.DockWidgetArea.TopDockWidgetArea
    )
    capture_container = QWidget(window.capture_dock)
    capture_layout = QVBoxLayout(capture_container)
    window.capture_timeline_host = QWidget(capture_container)
    window.capture_timeline_host.setObjectName("capture_shared_timeline_host")
    window.capture_timeline_host.setProperty(
        "capture_timeline_controls_variant", "full"
    )
    QVBoxLayout(window.capture_timeline_host)
    capture_layout.addWidget(window.capture_timeline_host)
    window.capture_tabs = QTabWidget(capture_container)
    capture_layout.addWidget(window.capture_tabs, 1)
    window.screen_capture_widget = _CaptureWidget(window.capture_tabs)
    other_tab = QWidget(window.capture_tabs)
    feature_tab = QWidget(window.capture_tabs)
    inspector_tab = QWidget(window.capture_tabs)
    learning_tab = QWidget(window.capture_tabs)
    window.feature_tab = feature_tab
    window.inspector_tab = inspector_tab
    window.learning_tab = learning_tab
    window.capture_tabs.addTab(window.screen_capture_widget, "Capture")
    window.capture_tabs.addTab(other_tab, "CV")
    window.capture_tabs.addTab(feature_tab, "Features")
    window.capture_tabs.addTab(inspector_tab, "Image Inspector")
    window.capture_tabs.addTab(learning_tab, "Datasets and training")
    window.capture_tabs.setCurrentIndex(1)
    window.capture_dock.setWidget(capture_container)
    window.screen_capture_widget.mount_timeline_presentation(
        window.capture_timeline_host
    )
    window.addDockWidget(
        Qt.DockWidgetArea.BottomDockWidgetArea,
        window.capture_dock,
    )
    window.sequence_workspace = _SequenceWorkspace()

    binder = install_sequence_dock_tab(window)
    window.layout_mutations.clear()
    window.show()
    qtbot.waitUntil(window.isVisible)
    return window, central, other_tab, binder


def test_sequence_is_a_regular_page_of_the_existing_bottom_dock(qtbot):
    window, central, other_tab, binder = _layout_window(qtbot)

    assert binder is not None
    assert isinstance(window.sequence_workspace_tab_page, QWidget)
    assert (
        window.sequence_workspace_tab_page.layout().indexOf(
            window.sequence_workspace
        )
        == 0
    )
    assert (
        window.sequence_workspace_tab_page.sizePolicy().verticalPolicy()
        == QSizePolicy.Policy.Ignored
    )
    assert window.sequence_workspace_tab_page.minimumHeight() == 0
    assert window.capture_dock.widget().layout().indexOf(
        window.capture_timeline_host
    ) == 0
    assert window.capture_dock.widget().layout().indexOf(
        window.capture_tabs
    ) == 1
    assert window.dockWidgetArea(window.capture_dock) == (
        Qt.DockWidgetArea.BottomDockWidgetArea
    )
    assert not window.capture_dock.isFloating()
    assert window.centralWidget() is central
    assert window.program_mode == "industrial"
    assert not hasattr(window, "workspace_combo")
    assert not hasattr(window, "sequence_workspace_host_adapter")
    assert not hasattr(window, "sequence_workspace_reset_action")

    sequence_index = window.capture_tabs.indexOf(
        window.sequence_workspace_tab_page
    )
    assert sequence_index >= 0
    assert window.capture_tabs.tabToolTip(sequence_index)
    window.capture_tabs.setTabText(sequence_index, "stale")
    window.sequence_tab_action.setText("stale")
    retranslate_capture_tabs(window)
    assert window.capture_tabs.tabText(sequence_index) == (
        "Последовательности кадров"
    )
    assert window.sequence_tab_action.text() == (
        "Открыть «Последовательности кадров»"
    )
    window.capture_tabs.setCurrentIndex(sequence_index)

    assert binder.is_active
    assert window.sequence_workspace.canvas_enabled_calls[-1] is True
    assert window.sequence_workspace.refresh_calls == 1
    assert window.screen_capture_widget.timeline_mounts[-1] is (
        window.capture_timeline_host
    )
    assert window.screen_capture_widget.timeline_state == {
        "current_frame": 8,
        "total_frames": 42,
    }
    assert window.capture_timeline_host.property(
        "capture_timeline_controls_variant"
    ) == "full"
    assert window.layout_mutations == []
    assert not window.capture_dock.isFloating()
    assert window.dockWidgetArea(window.capture_dock) == (
        Qt.DockWidgetArea.BottomDockWidgetArea
    )
    assert window.centralWidget() is central

    window.capture_tabs.setCurrentWidget(other_tab)

    assert not binder.is_active
    assert window.sequence_workspace.canvas_enabled_calls[-1] is False
    assert window.screen_capture_widget.timeline_host is (
        window.capture_timeline_host
    )
    assert not window.screen_capture_widget.timeline_releases
    for page in (
        window.feature_tab,
        window.inspector_tab,
        window.learning_tab,
    ):
        window.capture_tabs.setCurrentWidget(page)
        assert window.screen_capture_widget.timeline_host is (
            window.capture_timeline_host
        )
        assert window.screen_capture_widget.timeline_state == {
            "current_frame": 8,
            "total_frames": 42,
        }
    assert window.layout_mutations == []


def test_sequence_tab_follows_dock_visibility_and_keeps_navigation_shortcut(
    qtbot,
):
    window, _central, other_tab, binder = _layout_window(qtbot)
    sequence_page = window.sequence_workspace_tab_page
    window.capture_tabs.setCurrentWidget(sequence_page)
    qtbot.waitUntil(lambda: binder.is_active)

    mounts_before_hide = len(
        window.screen_capture_widget.timeline_mounts
    )
    window.capture_dock.hide()

    qtbot.waitUntil(lambda: not binder.is_active)
    assert window.screen_capture_widget.timeline_host is (
        window.capture_timeline_host
    )
    assert not window.screen_capture_widget.timeline_releases

    window.capture_dock.show()

    qtbot.waitUntil(lambda: binder.is_active)
    assert len(window.screen_capture_widget.timeline_mounts) == mounts_before_hide
    assert window.screen_capture_widget.timeline_host is (
        window.capture_timeline_host
    )

    window.capture_tabs.setCurrentWidget(other_tab)
    window.capture_dock.hide()
    window.sequence_tab_action.trigger()

    qtbot.waitUntil(lambda: binder.is_active)
    assert window.capture_tabs.currentWidget() is sequence_page
    assert not window.capture_dock.isHidden()
    assert window.sequence_tab_action.shortcut().toString() == "Ctrl+Shift+Q"
    assert window.sequence_tab_action.toolTip()
    assert window.sequence_tab_action.statusTip()
    assert window.layout_mutations == []
