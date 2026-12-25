"""Processing borrows the Capture timeline without taking ownership of it."""

from types import SimpleNamespace

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget

from screen_selector.cv.panel.capture_bar import (
    cleanup_capture_bar,
    init_capture_bar,
    refresh_capture_bar,
)
from screen_selector.cv.panel.video_workspace import VideoCvWorkspace


class _Timeline(QWidget):
    track_item_clicked = Signal(str, object)

    def __init__(self, parent, *, selection):
        super().__init__(parent)
        self.timeline_metrics_source = None
        self.selection = selection
        self.metrics_bindings = []

    def set_timeline_metrics_source(self, source):
        self.timeline_metrics_source = source
        self.metrics_bindings.append(source)

    def get_interval_selection_snapshot(self):
        return self.selection

    def apply_interval_selection_snapshot(self, snapshot):
        self.selection = snapshot


class _CaptureWidget(QWidget):
    timeline_presentation_host_changed = Signal(object)

    def __init__(self):
        super().__init__()
        self.controller = SimpleNamespace(model=object())
        self.host = _Timeline(self, selection={"selection_id": "capture"})

    def get_timeline_presentation_host(self):
        return self.host

    def replace_host(self, host):
        self.host = host
        self.timeline_presentation_host_changed.emit(host)


class _TrackObserver:
    bind_timeline_host = VideoCvWorkspace.bind_timeline_host

    def __init__(self):
        self._timeline_host = None
        self.clicked = []
        self.range_refreshes = 0

    def _timeline_track_clicked(self, track_id, payload):
        self.clicked.append((track_id, payload))

    def refresh_run_range_summary(self, *_args):
        # The workspace re-reads the timeline's interval after every binding.
        self.range_refreshes += 1


def _build_panel(qtbot):
    capture = _CaptureWidget()
    panel = QWidget()
    qtbot.addWidget(capture)
    qtbot.addWidget(panel)
    panel.mw = SimpleNamespace(screen_capture_widget=capture)
    panel.context_ports = SimpleNamespace(close_callbacks=[])
    panel.capture_bar = None
    panel._capture_bar_host_connection = None
    panel.video_cv_workspace = _TrackObserver()
    return panel, capture


def test_processing_borrows_capture_timeline_and_keeps_shared_selection(qtbot):
    panel, capture = _build_panel(qtbot)
    init_capture_bar(panel)

    assert panel.capture_bar is capture.host
    assert capture.host.parentWidget() is capture
    assert capture.host.timeline_metrics_source is panel
    assert panel.capture_bar.get_interval_selection_snapshot() == {"selection_id": "capture"}

    panel.capture_bar.apply_interval_selection_snapshot({"selection_id": "shared"})
    refresh_capture_bar(panel)
    assert capture.host.selection == {"selection_id": "shared"}
    assert capture.host.metrics_bindings == [panel]

    panel.context_ports.close_callbacks[0]()
    assert capture.host.parentWidget() is capture
    assert capture.host.timeline_metrics_source is None
    assert panel.capture_bar is None


def test_capture_host_replacement_rebinds_cv_clicks_once(qtbot):
    panel, capture = _build_panel(qtbot)
    first = capture.host
    init_capture_bar(panel)
    first.track_item_clicked.emit("first", {"frame": 1})

    second = _Timeline(capture, selection={"selection_id": "new"})
    capture.replace_host(second)
    refresh_capture_bar(panel)
    first.track_item_clicked.emit("stale", {})
    second.track_item_clicked.emit("second", {"frame": 2})

    assert panel.video_cv_workspace.clicked == [
        ("first", {"frame": 1}),
        ("second", {"frame": 2}),
    ]
    assert first.timeline_metrics_source is None
    assert second.metrics_bindings == [panel]
    assert first.parentWidget() is capture
    assert second.parentWidget() is capture

    cleanup_capture_bar(panel)
    replacement = _Timeline(capture, selection={"selection_id": "later"})
    capture.replace_host(replacement)
    replacement.track_item_clicked.emit("later", {})
    assert panel.capture_bar is None
    assert panel.video_cv_workspace.clicked[-1][0] == "second"


def test_cleanup_preserves_new_metrics_owner(qtbot):
    panel, capture = _build_panel(qtbot)
    init_capture_bar(panel)
    other_owner = object()
    capture.host.timeline_metrics_source = other_owner

    cleanup_capture_bar(panel)

    assert capture.host.timeline_metrics_source is other_owner
    assert capture.host.metrics_bindings == [panel]
