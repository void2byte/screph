from types import SimpleNamespace

from PySide6.QtCore import QObject, Signal, Qt
from PySide6.QtWidgets import QWidget

from screen_selector.cv.timeline.adapters.advanced_timeline_adapter import AdvancedTimelineAdapter
from screen_selector.cv.timeline.integration.host_context import TimelineHostContext
from screen_selector.cv.timeline.selection.models import TimelineInterval, TimelineIntervalSelection, TimelineSelectionSnapshot


class _Backend(QObject):
    playback_stopped = Signal()

    def __init__(self):
        super().__init__()
        self.calls = []
        self.filter_calls = []

    def get_frame_info(self):
        return {"current_frame": 0, "total_frames": 20, "playback_state": "stopped", "frame_rate": 10}

    def set_playback_ranges(self, ranges, mode):
        self.calls.append((ranges, mode))
        # Changing a live Capture scope pauses and synchronously refreshes UI.
        self.playback_stopped.emit()

    def set_playback_frame_filter(self, ranges):
        self.filter_calls.append(ranges)
        self.playback_stopped.emit()


def test_adapter_projects_scopes_and_exact_bounds_without_recursive_refresh(qtbot, monkeypatch, tmp_path):
    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.persistence.timeline_selection_state_path",
        lambda: tmp_path / "selection.json",
    )
    host = QWidget()
    qtbot.addWidget(host)
    backend = _Backend()
    source = SimpleNamespace(get_frame_count=lambda: 20, get_fps=lambda: 10)
    context = TimelineHostContext("capture", "screen", host, backend, source, None)
    adapter = AdvancedTimelineAdapter(host, context)
    try:
        adapter.bind()
        widget = adapter.widget()
        assert backend.calls[-1] == ((), "whole")
        backend.calls.clear()
        widget.playback_scope_picker.set_mode("active")
        assert backend.calls == [((), "active")]
        first = TimelineIntervalSelection(
            interval=TimelineInterval(2, 6), is_draft=False, source="timeline", selection_id="first",
        )
        second = TimelineIntervalSelection(
            interval=TimelineInterval(10, 12), is_draft=False, source="timeline", selection_id="second",
        )
        widget.apply_interval_selection_snapshot(TimelineSelectionSnapshot(
            selections=(first, second), active=first,
        ))
        assert backend.calls[-1] == (((2, 6),), "active")
        widget.playback_scope_picker.set_mode("selected")
        assert backend.calls[-1] == (((2, 6), (10, 12)), "selected")
        before = len(backend.calls)
        widget._refresh_ui()
        assert len(backend.calls) == before

        widget.set_selection_details_expanded(True)
        host.resize(800, 600)
        host.show()
        bounds = widget.selection_list_editor.bounds_editor
        bounds.start_spin.setFocus()
        bounds.start_spin.selectAll()
        qtbot.keyClicks(bounds.start_spin, "5")
        qtbot.keyClick(bounds.start_spin, Qt.Key.Key_Return)
        assert widget.get_active_interval_selection().interval == TimelineInterval(4, 6)
        assert backend.calls[-1] == (((4, 6), (10, 12)), "selected")
        widget.clear_interval_selection()
        assert backend.calls[-1] == ((), "selected")
    finally:
        adapter.cleanup()


def test_adapter_seeds_updates_and_releases_transient_view_filter(qtbot, monkeypatch, tmp_path):
    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.persistence.timeline_selection_state_path",
        lambda: tmp_path / "selection.json",
    )
    host = QWidget()
    qtbot.addWidget(host)
    backend = _Backend()
    source = SimpleNamespace(get_frame_count=lambda: 20, get_fps=lambda: 10)
    adapter = AdvancedTimelineAdapter(host, TimelineHostContext("capture", "screen", host, backend, source, None))
    widget = adapter.widget()
    try:
        widget.set_frame_count(20)
        widget.set_frame_scope((2, 3, 7), label="branch")
        adapter.bind()
        assert backend.filter_calls[-1] == ((2, 3), (7, 7))
        backend.filter_calls.clear()
        widget.set_frame_scope((4, 9), label="other branch")
        assert backend.filter_calls == [((4, 4), (9, 9))]
        widget.set_frame_scope((), label="unbound branch")
        assert backend.filter_calls[-1] == ()
        widget.set_frame_scope(None, label="all")
        assert backend.filter_calls[-1] is None
        widget.set_frame_scope((7,))
    finally:
        adapter.cleanup()
    assert backend.filter_calls[-1] is None
