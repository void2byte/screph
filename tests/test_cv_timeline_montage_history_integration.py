"""The visible Capture timeline routes interval and montage edits to one history."""
from types import SimpleNamespace
from unittest.mock import Mock

from PySide6.QtCore import QObject
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QWidget, QVBoxLayout

from screen_selector.capture.application.timeline_edit_history import CaptureTimelineEditHistory
from screen_selector.capture.application.timeline_editing import delete_selected_frames
from screen_selector.capture.domain.external_sources import MediaSourceSpec
from screen_selector.capture.domain.frame_bound_image_series_index import FrameBoundImageSeriesCapture
from screen_selector.capture.model import ScreenCaptureModel
from screen_selector.capture.controller import ScreenCaptureController
from screen_selector.cv.timeline.adapters.advanced_timeline_adapter import AdvancedTimelineAdapter
from screen_selector.cv.timeline.integration.host_context import TimelineHostContext
from screen_selector.cv.timeline.selection.models import TimelineInterval, TimelineIntervalSelection, TimelineSelectionSnapshot
from screen_selector.cv.timeline.settings import TimelineModuleSettings
from screen_selector.cv.timeline.widget import CVAdvancedTimelineWidget
from screen_selector.selector.application.frame_bound_image_series_index_service import FrameBoundImageSeriesIndexService
from screen_selector.selector.application.frame_bound_series_capture_controller import FrameBoundSeriesCaptureController
from screen_selector.selector.application.undo.project_undo_service import ProjectUndoService
from screen_selector.selector.application.undo.undo_context_registry import UndoContextRegistry
from screen_selector.selector.application.undo.undo_router import UndoRouter
from screen_selector.selector.main_window import MainWindow


class _Window(QWidget):
    _register_timeline_history = MainWindow._register_timeline_history


class _CaptureOwner(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.parent_widget = window
        self.model = ScreenCaptureModel(self)
        self.timeline_edit_history = CaptureTimelineEditHistory(self)
        self.playback_controller = SimpleNamespace(stop_playback=Mock())
        self.source_controller = SimpleNamespace(is_stream_active=False,
            commit_virtual_timeline_edit=Mock(return_value=True))
        self._cleanup_started = False
        self._selected_timeline_track_item = {}
        self._sync_preview_to_current_frame = Mock()
        self._update_action_cv_input_availability = Mock()

    def is_recording(self):
        return False

    is_paused = has_pending_media_import = _has_active_video_cut_worker = is_recording


def test_capture_selection_delete_and_ctrl_z_share_project_history(qtbot, monkeypatch, tmp_path):
    monkeypatch.setattr("screen_selector.cv.timeline.selection.persistence.timeline_selection_state_path",
        lambda: tmp_path / "selection.json")
    window = _Window()
    qtbot.addWidget(window)
    window.project_undo_service = ProjectUndoService(parent=window)
    window.undo_context_registry = UndoContextRegistry(parent=window)
    window.undo_context_registry.register(window.project_undo_service.adapter, project_fallback=True)
    window.undo_router = UndoRouter(window.undo_context_registry, action_parent=window)
    owner = _CaptureOwner(window)
    directory = tmp_path / "frames"
    directory.mkdir()
    paths = []
    for index in range(5):
        path = directory / f"{index}.png"
        image = QImage(8, 6, QImage.Format.Format_RGB32)
        image.fill(QColor(index * 40, 10, 20))
        assert image.save(str(path))
        paths.append(str(path))
    spec = MediaSourceSpec(kind="image_folder", path=str(directory), frame_count=5,
        resolved_frame_paths=tuple(paths))
    assert owner.model.frame_manager.set_external_media_sources([spec], 32, True, .8)
    context = TimelineHostContext("capture", "screen", window, owner.model, owner.model, None)
    adapter = AdvancedTimelineAdapter(window, context)
    widget = adapter.widget()
    layout = QVBoxLayout(window)
    layout.addWidget(widget)
    index_service = FrameBoundImageSeriesIndexService()
    series = FrameBoundSeriesCaptureController(window, index_service)
    series.index_service.add_capture("area", FrameBoundImageSeriesCapture(
        capture_id="capture", frame_index=2, image_series_entry_id="entry"))
    widget.set_frame_bound_series_source(series)
    owner.view = SimpleNamespace(
        capture_timeline_edit_state=widget.capture_timeline_edit_state,
        restore_timeline_edit_state=widget.restore_timeline_edit_state,
        set_timeline_edit_replaying=widget.set_timeline_edit_replaying,
        apply_timeline_selection_snapshot=widget.apply_interval_selection_snapshot,
        update_timeline=widget.update_timeline,
        clear_preview=Mock(), update_info_message=Mock(), show_warning_message=Mock(),
    )
    owner._selected_timeline_frame_ranges = lambda: [(row.interval.start_frame, row.interval.end_frame)
        for row in widget.get_interval_selection_snapshot().selections if row.interval is not None]
    owner._resolve_frame_bound_delete_policy = lambda ranges: "delete"
    owner._bounded_current_frame = lambda count: min(owner.model.get_current_frame_number(), count - 1)
    owner._remap_timeline_view_frame_bound_data_after_delete = widget.remap_frame_bound_data_after_delete
    try:
        adapter.bind()
        service = window.project_undo_service
        assert owner.model.timeline_history_service is service
        assert widget.timeline_history_service is service
        assert widget._unified_history_adapter is service.adapter
        window._register_timeline_history(widget, owner_id="capture")
        window._register_timeline_history(widget, owner_id="capture")
        assert window.undo_context_registry.project_adapter is service.adapter
        assert window.undo_context_registry.keys() == (service.adapter.key,)

        selection = TimelineIntervalSelection(interval=TimelineInterval(1, 2), is_draft=False,
            source="timeline", selection_id="selected")
        widget.apply_interval_selection_snapshot(TimelineSelectionSnapshot(selections=(selection,), active=selection))
        assert service.stack.count() == 1
        assert widget.timeline_metrics_history.record_payload({"metrics": {"confidence": .8}}, frame_index=2)
        original_metrics = widget.timeline_metrics_history.capture_edit_state()
        original_series = series.capture_project_state()
        assert delete_selected_frames(owner, confirm=False) == 2
        assert service.stack.count() == 2
        assert owner.model.get_frame_count() == 3
        assert not widget.timeline_metrics_history.records()
        assert not index_service.captures_for_area("area")
        assert not widget.get_interval_selection_snapshot().selections

        window.resize(900, 500)
        window.show()
        window.activateWindow()
        widget.timeline_canvas.setFocus()
        qtbot.waitUntil(lambda: window.undo_router.active_adapter is service.adapter)
        assert "Ctrl+Z" in [key.toString() for key in window.undo_router.undo_action.shortcuts()]
        # Avoid depending on native window activation in offscreen runs.
        # Trigger the QAction owning Ctrl+Z/Ctrl+Y, not service.undo directly.
        window.undo_router.undo_action.trigger()
        qtbot.waitUntil(lambda: service.stack.index() == 1)
        assert owner.model.get_frame_count() == 5
        assert widget.get_active_interval_selection().interval == TimelineInterval(1, 2)
        assert widget.timeline_metrics_history.capture_edit_state() == original_metrics
        assert series.capture_project_state() == original_series
        assert [owner.model.frame_manager.get_frame(i).toImage().pixelColor(0, 0).red()
                for i in range(5)] == [0, 40, 80, 120, 160]
        window.undo_router.undo_action.trigger()
        qtbot.waitUntil(lambda: service.stack.index() == 0)
        assert not widget.get_interval_selection_snapshot().selections
        window.undo_router.redo_action.trigger()
        qtbot.waitUntil(lambda: service.stack.index() == 1)
        assert widget.get_active_interval_selection().interval == TimelineInterval(1, 2)
        window.undo_router.redo_action.trigger()
        qtbot.waitUntil(lambda: service.stack.index() == 2)
        assert owner.model.get_frame_count() == 3
        assert not widget.timeline_metrics_history.records()
        assert not index_service.captures_for_area("area")
        assert not widget.get_interval_selection_snapshot().selections
        assert service.stack.count() == 2
    finally:
        window.undo_router.dispose()
        adapter.cleanup()
        window.project_undo_service.stack.clear()
        owner.model.cleanup()


def test_controller_clip_removal_is_one_montage_command_restoring_bound_data(qtbot, monkeypatch, tmp_path):
    monkeypatch.setattr("screen_selector.cv.timeline.selection.persistence.timeline_selection_state_path",
        lambda: tmp_path / "selection.json")
    window = _Window()
    qtbot.addWidget(window)
    window.project_undo_service = ProjectUndoService(parent=window)
    owner = _CaptureOwner(window)
    owner.timeline_clip_remove_requested = Mock()
    owner._on_error = Mock()
    owner.source_controller.remove_media_clip_from_timeline = Mock(
        side_effect=AssertionError("Clip deletion must not reimport the source"))
    specs = []
    for group in range(2):
        directory = tmp_path / f"clip-{group}"
        directory.mkdir()
        paths = []
        for index in range(2):
            path = directory / f"{index}.png"
            image = QImage(8, 6, QImage.Format.Format_RGB32)
            image.fill(QColor((group * 2 + index) * 40, 10, 20))
            assert image.save(str(path))
            paths.append(str(path))
        specs.append(MediaSourceSpec(kind="image_folder", path=str(directory), frame_count=2,
            resolved_frame_paths=tuple(paths)))
    assert owner.model.frame_manager.set_external_media_sources(specs, 32, True, .8)
    widget = CVAdvancedTimelineWidget(parent=window, frame_source=owner.model,
        settings=TimelineModuleSettings())
    qtbot.addWidget(widget)
    widget.set_timeline_history_service(owner.model.timeline_history_service)
    widget.set_frame_count(4)
    index_service = FrameBoundImageSeriesIndexService()
    series = FrameBoundSeriesCaptureController(window, index_service)
    for frame in (1, 3):
        index_service.add_capture("area", FrameBoundImageSeriesCapture(
            capture_id=f"capture-{frame}", frame_index=frame, image_series_entry_id=f"entry-{frame}"))
        assert widget.timeline_metrics_history.record_payload({"metrics": {"confidence": .8}}, frame_index=frame)
    widget.set_frame_bound_series_source(series)
    owner.view = SimpleNamespace(
        capture_timeline_edit_state=widget.capture_timeline_edit_state,
        restore_timeline_edit_state=widget.restore_timeline_edit_state,
        set_timeline_edit_replaying=widget.set_timeline_edit_replaying,
        apply_timeline_selection_snapshot=widget.apply_interval_selection_snapshot,
        update_timeline=widget.update_timeline,
        clear_preview=Mock(), update_info_message=Mock(), show_warning_message=Mock(),
    )
    owner._resolve_frame_bound_delete_policy = Mock(return_value="delete")
    owner._bounded_current_frame = lambda count: min(owner.model.get_current_frame_number(), count - 1)
    owner._remap_timeline_view_frame_bound_data_after_delete = widget.remap_frame_bound_data_after_delete
    try:
        original_metrics = widget.timeline_metrics_history.capture_edit_state()
        original_series = series.capture_project_state()
        service = window.project_undo_service
        assert ScreenCaptureController.remove_timeline_media_clip(owner, {"clip_id": specs[0].clip_id})
        owner._resolve_frame_bound_delete_policy.assert_called_once_with([(0, 1)])
        owner.source_controller.remove_media_clip_from_timeline.assert_not_called()
        assert service.stack.count() == 1
        assert owner.model.get_frame_count() == 2
        assert [record.frame_index for record in widget.timeline_metrics_history.records()] == [1]
        assert [capture.frame_index for capture in index_service.captures_for_area("area")] == [1]
        assert service.undo().ok
        assert owner.model.get_frame_count() == 4
        assert widget.timeline_metrics_history.capture_edit_state() == original_metrics
        assert series.capture_project_state() == original_series
        assert [owner.model.frame_manager.get_frame(i).toImage().pixelColor(0, 0).red()
                for i in range(4)] == [0, 40, 80, 120]
        assert service.redo().ok
        assert owner.model.get_frame_count() == 2
        assert [owner.model.frame_manager.get_frame(i).toImage().pixelColor(0, 0).red()
                for i in range(2)] == [80, 120]
        assert [record.frame_index for record in widget.timeline_metrics_history.records()] == [1]
        assert [capture.frame_index for capture in index_service.captures_for_area("area")] == [1]
        assert service.stack.count() == 1
    finally:
        widget.cleanup()
        window.project_undo_service.stack.clear()
        owner.model.cleanup()
