from types import SimpleNamespace

from screen_selector.cv.timeline.selection import (
    IntervalSelectionController,
    TimelineSelectionCoordinator,
    build_timeline_selection_region_backend,
)
from screen_selector.cv.timeline.timeline_canvas import TimelineCanvas
from screen_selector.cv.timeline.frame_projection import TimelineFrameProjection


class _Recorder:
    def __init__(self) -> None:
        self.calls = []

    def emit(self, *args) -> None:
        self.calls.append(args)


class _CanvasStub:
    INTERACTION_IDLE = TimelineCanvas.INTERACTION_IDLE
    INTERACTION_CREATE_SELECTION = TimelineCanvas.INTERACTION_CREATE_SELECTION
    INTERACTION_EDIT_ACTIVE_SELECTION = TimelineCanvas.INTERACTION_EDIT_ACTIVE_SELECTION

    def __init__(self) -> None:
        self.snapshots = []

    def set_interval_selection(self, snapshot) -> None:
        self.snapshots.append(snapshot)

    def set_interaction_mode(self, mode: str) -> None:
        self.mode = mode


class _HostStub:
    @property
    def frame_projection(self):
        return TimelineFrameProjection(getattr(self._state, "frame_count", 1000))

    def __init__(self) -> None:
        self.timeline_canvas = _CanvasStub()
        self._selection_controller = IntervalSelectionController(
            region_backend=build_timeline_selection_region_backend()
        )
        self._selection_state = None
        self.interval_selection_changed = _Recorder()
        self.interval_selection_committed = _Recorder()
        self.interval_selection_cleared = _Recorder()
        self.plugin_events = []
        self.current_frame = None
        self.visible_range = None
        self.refreshed = 0
        self.interaction_modes = []
        self.status_messages = []
        self._state = SimpleNamespace(current_frame=0)

    def _refresh_ui(self) -> None:
        self.refreshed += 1

    def _dispatch_plugin_event(self, name: str, **payload) -> None:
        self.plugin_events.append((name, payload))

    def _set_selection_interaction_mode(self, mode: str) -> None:
        self.interaction_modes.append(mode)
        self.timeline_canvas.set_interaction_mode(mode)

    def set_current_frame(self, frame_index: int) -> None:
        self.current_frame = frame_index

    def set_visible_range(self, start_frame: int, end_frame: int) -> None:
        self.visible_range = (start_frame, end_frame)

    def set_status_message(self, message: str) -> None:
        self.status_messages.append(message)


def test_exact_interval_bounds_persist_with_existing_commit_contract(monkeypatch):
    persisted = []
    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.coordinator.save_timeline_selection_snapshot",
        persisted.append,
    )
    host = _HostStub()
    host._state.frame_count = 20
    coordinator = TimelineSelectionCoordinator(host)
    coordinator.handle_interval_selection_started(2, False)
    coordinator.handle_interval_selection_finished(2, 6, False)
    original = coordinator.selection_snapshot()
    selection_id = original.active.selection_id
    coordinator.update_interval_selection_bounds(selection_id, 4, 9)
    edited = coordinator.selection_snapshot()
    assert edited.active.interval.normalized_start_frame == 4
    assert edited.active.interval.normalized_end_frame == 9
    assert persisted[-1] == edited
    assert host.interval_selection_committed.calls[-1] == (edited,)
    assert host.plugin_events[-1][0] == "interval_selection_region_committed"
    coordinator.update_interval_selection_bounds(selection_id, 0, 20)
    assert coordinator.selection_snapshot() == edited
    assert host.status_messages
    assert host._selection_controller.undo() == original


def test_explicit_timeline_history_service_owns_numeric_undo_and_replay_guard(qapp, monkeypatch):
    from screen_selector.selector.application.undo.project_undo_service import ProjectUndoService

    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.coordinator.save_timeline_selection_snapshot",
        lambda snapshot: None,
    )
    host = _HostStub()
    host._state.frame_count = 20
    service = ProjectUndoService()
    fallback = ProjectUndoService()
    host.timeline_history_service = service
    host.window = lambda: SimpleNamespace(project_undo_service=fallback)
    coordinator = TimelineSelectionCoordinator(host)
    coordinator.handle_interval_selection_started(2, False)
    coordinator.handle_interval_selection_finished(2, 6, False)
    original = coordinator.selection_snapshot()
    coordinator.update_interval_selection_bounds(original.active.selection_id, 4, 9)
    edited = coordinator.selection_snapshot()
    assert service.stack.count() == 2
    assert fallback.stack.count() == 0
    coordinator.undo_interval_selection_change()
    assert coordinator.selection_snapshot() == original
    assert service.stack.count() == 2
    assert coordinator.can_redo
    coordinator.redo_interval_selection_change()
    assert coordinator.selection_snapshot() == edited
    host._timeline_edit_replaying = True
    coordinator.clear_interval_selection()
    assert service.stack.count() == 2


def test_selection_coordinator_commits_interval_and_emits_contract(monkeypatch):
    host = _HostStub()
    coordinator = TimelineSelectionCoordinator(host)
    persisted = []
    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.coordinator.save_timeline_selection_snapshot",
        lambda snapshot: persisted.append(snapshot),
    )

    coordinator.handle_interval_selection_started(5, False)
    coordinator.handle_interval_selection_finished(5, 9, False)

    snapshot = host.timeline_canvas.snapshots[-1]
    assert snapshot.active is not None
    assert snapshot.active.interval.normalized_start_frame == 5
    assert snapshot.active.interval.normalized_end_frame == 9
    assert host.interval_selection_changed.calls
    assert host.interval_selection_committed.calls
    assert persisted
    assert host.plugin_events[-1][0] == "interval_selection_committed"


def test_selection_coordinator_focuses_active_interval(monkeypatch):
    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.coordinator.save_timeline_selection_snapshot",
        lambda snapshot: None,
    )
    host = _HostStub()
    coordinator = TimelineSelectionCoordinator(host)

    coordinator.handle_interval_selection_started(12, False)
    coordinator.handle_interval_selection_finished(12, 18, False)
    coordinator.focus_active_interval_selection()

    assert host.current_frame == 12
    assert host.visible_range == (12, 18)


def test_selection_coordinator_remove_active_selection_during_edit_resets_mode(monkeypatch):
    host = _HostStub()
    coordinator = TimelineSelectionCoordinator(host)
    persisted = []
    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.coordinator.save_timeline_selection_snapshot",
        lambda snapshot: persisted.append(snapshot),
    )

    coordinator.handle_interval_selection_started(20, False)
    coordinator.handle_interval_selection_finished(20, 30, False)
    active = coordinator.get_active_interval_selection()
    assert active is not None

    coordinator.handle_active_interval_region_preview_changed(22, 28)
    coordinator.remove_interval_selection(active.selection_id)

    assert host.timeline_canvas.mode == TimelineCanvas.INTERACTION_IDLE
    assert host.interval_selection_cleared.calls
    assert host.plugin_events[-1][0] == "interval_selection_removed"
    assert persisted


def test_selection_coordinator_duplicates_active_interval(monkeypatch):
    host = _HostStub()
    coordinator = TimelineSelectionCoordinator(host)
    persisted = []
    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.coordinator.save_timeline_selection_snapshot",
        lambda snapshot: persisted.append(snapshot),
    )
    committed = host._selection_controller.commit_interval(5, 7, False)

    coordinator.duplicate_interval_selection(committed.active.selection_id)

    snapshot = host.timeline_canvas.snapshots[-1]
    assert len(snapshot.selections) == 2
    assert snapshot.active.interval.normalized_start_frame == 8
    assert snapshot.active.interval.normalized_end_frame == 10
    assert host.plugin_events[-1][0] == "interval_selection_duplicated"
    assert host.status_messages[-1] == "Интервал дублирован: 9-11"
    assert persisted


def test_selection_coordinator_splits_interval_at_current_frame(monkeypatch):
    host = _HostStub()
    coordinator = TimelineSelectionCoordinator(host)
    persisted = []
    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.coordinator.save_timeline_selection_snapshot",
        lambda snapshot: persisted.append(snapshot),
    )
    committed = host._selection_controller.commit_interval(10, 15, False)
    host._state.current_frame = 13

    coordinator.split_interval_selection_at_current_frame(committed.active.selection_id)

    snapshot = host.timeline_canvas.snapshots[-1]
    assert len(snapshot.selections) == 2
    assert snapshot.active.interval.normalized_start_frame == 13
    assert snapshot.active.interval.normalized_end_frame == 15
    assert host.plugin_events[-1][0] == "interval_selection_split"
    assert host.status_messages[-1] == "Интервал разделён по кадру 14."
    assert persisted


def test_selection_coordinator_merges_adjacent_intervals(monkeypatch):
    host = _HostStub()
    coordinator = TimelineSelectionCoordinator(host)
    persisted = []
    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.coordinator.save_timeline_selection_snapshot",
        lambda snapshot: persisted.append(snapshot),
    )
    first = host._selection_controller.commit_interval(2, 4, False)
    host._selection_controller.begin_interval(5, True)
    second = host._selection_controller.commit_interval(5, 7, True)
    del first

    coordinator.merge_interval_selection_with_neighbors(second.active.selection_id)

    snapshot = host.timeline_canvas.snapshots[-1]
    assert len(snapshot.selections) == 1
    assert snapshot.active.interval.normalized_start_frame == 2
    assert snapshot.active.interval.normalized_end_frame == 7
    assert host.plugin_events[-1][0] == "interval_selection_merged"
    assert host.status_messages[-1] == "Интервалы объединены: 3-8."
    assert persisted


def test_selection_coordinator_undoes_and_redoes_interval_changes(monkeypatch):
    host = _HostStub()
    coordinator = TimelineSelectionCoordinator(host)
    persisted = []
    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.coordinator.save_timeline_selection_snapshot",
        lambda snapshot: persisted.append(snapshot),
    )
    host._selection_controller.commit_interval(5, 7, False)
    committed = host._selection_controller.duplicate(
        host._selection_controller.snapshot().active.selection_id
    )
    del committed

    coordinator.undo_interval_selection_change()
    undone = host.timeline_canvas.snapshots[-1]
    coordinator.redo_interval_selection_change()
    redone = host.timeline_canvas.snapshots[-1]

    assert len(undone.selections) == 1
    assert len(redone.selections) == 2
    assert host.plugin_events[-2][0] == "interval_selection_undo"
    assert host.plugin_events[-1][0] == "interval_selection_redo"
    assert host.status_messages[-2] == "Последнее изменение интервалов отменено."
    assert host.status_messages[-1] == "Последнее изменение интервалов повторено."
    assert persisted
