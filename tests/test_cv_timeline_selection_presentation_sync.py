from screen_selector.cv.timeline.selection import (
    IntervalSelectionController,
    TimelineSelectionCoordinator,
    build_timeline_selection_region_backend,
)
from screen_selector.cv.timeline.timeline_canvas import TimelineCanvas


class _SnapshotSink:
    def __init__(self) -> None:
        self.snapshots = []

    def set_snapshot(self, snapshot) -> None:
        self.snapshots.append(snapshot)


class _CanvasStub:
    INTERACTION_IDLE = TimelineCanvas.INTERACTION_IDLE

    def __init__(self) -> None:
        self.selection_snapshots = []

    def set_interval_selection(self, snapshot) -> None:
        self.selection_snapshots.append(snapshot)

    def set_interaction_mode(self, mode: str) -> None:
        self.mode = mode


class _HostStub:
    def __init__(self) -> None:
        self.timeline_canvas = _CanvasStub()
        self.selection_toolbar = _SnapshotSink()
        self.selection_summary = _SnapshotSink()
        self.selection_list_editor = _SnapshotSink()
        self._selection_controller = IntervalSelectionController(
            region_backend=build_timeline_selection_region_backend()
        )
        self._selection_state = None
        self._state = type(
            "_State",
            (),
            {
                "implementation": "advanced",
                "frame_count": 0,
                "frame_rate": 0.0,
                "current_frame": 0,
                "source_type": "screen",
            },
        )()
        self.status_message = ""
        self.plugin_event = None

    def set_status_message(self, message: str) -> None:
        self.status_message = message

    def _dispatch_plugin_event(self, name: str, **payload) -> None:
        self.plugin_event = (name, payload)


def test_selection_coordinator_syncs_selection_presentation_across_widgets():
    host = _HostStub()
    coordinator = TimelineSelectionCoordinator(host)

    host._selection_controller.begin_interval(4, False)
    host._selection_controller.commit_interval(4, 9, False)

    coordinator.sync_selection_presentation()

    canvas_snapshot = host.timeline_canvas.selection_snapshots[-1]
    toolbar_snapshot = host.selection_toolbar.snapshots[-1]
    summary_snapshot = host.selection_summary.snapshots[-1]
    list_snapshot = host.selection_list_editor.snapshots[-1]

    assert canvas_snapshot.active is not None
    assert toolbar_snapshot.active.selection_id == canvas_snapshot.active.selection_id
    assert summary_snapshot.active.selection_id == canvas_snapshot.active.selection_id
    assert list_snapshot.active.selection_id == canvas_snapshot.active.selection_id
