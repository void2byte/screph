from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication

from screen_selector.cv.timeline.widget import CVAdvancedTimelineWidget
from screen_selector.cv.timeline.metrics_history import TimelineMetricsHistory
from screen_selector.cv.timeline.tracks import TimelineTrackContext
from screen_selector.cv.timeline.tracks.builtin.confidence_track import ConfidenceTrack
from screen_selector.cv.timeline.tracks.builtin.classification_track import ClassificationTrack
from screen_selector.cv.timeline.tracks.builtin.detection_track import DetectionTrack


_APP = QApplication.instance() or QApplication([])


@pytest.fixture
def widget(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.persistence.timeline_selection_state_path",
        lambda: tmp_path / "selection.json",
    )
    widget = CVAdvancedTimelineWidget()
    widget.set_frame_count(20)
    yield widget
    widget.cleanup()
    widget.deleteLater()


def _choose(monkeypatch, index, during_menu=lambda: None):
    class Menu:
        def __init__(self, *_args):
            self.actions = []

        def addAction(self, _text):
            action = SimpleNamespace(setObjectName=lambda _name: None)
            self.actions.append(action)
            return action

        def exec(self, _point):
            during_menu()
            return self.actions[index]

        def deleteLater(self):
            pass

    monkeypatch.setattr("screen_selector.cv.timeline.track_item_menu.QMenu", Menu)


@pytest.mark.parametrize("kind", ["action_sequence", "action_cv", "cv_timeline_result"])
def test_item_range_opens_existing_editor_and_supports_undo(widget, monkeypatch, kind):
    _choose(monkeypatch, 0)
    widget.set_visible_range(5, 8)
    widget._on_track_item_context_menu_requested(
        "track", {"kind": kind, "start_frame": 2, "end_frame": 12}, QPoint()
    )
    selection = widget.get_active_interval_selection()
    assert (selection.interval.start_frame, selection.interval.end_frame) == (2, 12)
    assert not selection.is_draft
    assert widget._selection_details_expanded
    widget.update_interval_selection_metadata(selection.selection_id, label="Reviewed", tags=(), note="Check result")
    assert widget.get_active_interval_selection().note == "Check result"
    widget.undo_interval_selection_change()
    widget.undo_interval_selection_change()
    assert not widget.get_interval_selection_snapshot().selections


def test_add_item_range_preserves_existing_selection(widget, monkeypatch):
    _choose(monkeypatch, 0)
    widget._on_track_item_context_menu_requested(
        "actions", {"kind": "action_sequence", "start_frame": 0, "end_frame": 2}, QPoint()
    )
    first_id = widget.get_active_interval_selection().selection_id
    _choose(monkeypatch, 1)
    widget._on_track_item_context_menu_requested(
        "cv", {"kind": "cv_timeline_result", "start_frame": 6, "end_frame": 9}, QPoint()
    )
    snapshot = widget.get_interval_selection_snapshot()
    assert len(snapshot.selections) == 2
    assert snapshot.selections[0].selection_id == first_id
    assert snapshot.selections[1].selection_id != first_id
    assert snapshot.selections[1].interval.start_frame == 6


def test_menu_rejects_changed_source_during_nested_event_loop(widget, monkeypatch):
    warnings = []
    widget.warning_emitted.connect(warnings.append)
    _choose(monkeypatch, 0, lambda: setattr(widget, "timeline_frame_source", object()))
    widget._on_track_item_context_menu_requested(
        "cv", {"kind": "cv_timeline_result", "start_frame": 3, "end_frame": 5}, QPoint()
    )
    assert not widget.get_interval_selection_snapshot().selections
    assert warnings


def test_invalidated_range_is_not_retargeted_to_another_frame(widget, monkeypatch):
    _choose(monkeypatch, 0)
    widget._on_track_item_context_menu_requested(
        "cv", {"kind": "cv_timeline_result", "start_frame": -1, "end_frame": 5}, QPoint()
    )
    assert not widget.get_interval_selection_snapshot().selections


def test_annotation_burst_coalesces_track_repaint(widget, qtbot, monkeypatch):
    refresh = Mock()
    monkeypatch.setattr(widget, "_refresh_ui", refresh)
    for _ in range(8):
        widget.refresh_timeline_tracks()
    assert not refresh.called
    qtbot.waitUntil(lambda: refresh.call_count == 1)


@pytest.mark.parametrize("track_type", [ConfidenceTrack, ClassificationTrack, DetectionTrack])
@pytest.mark.parametrize("other_frame_result", [False, True])
def test_history_does_not_paint_latest_panel_result_on_unprocessed_frames(track_type, other_frame_result):
    metrics = {"confidence": 0.91, "labels": ["button"],
               "detections": {"objects": 2, "class_names": ["button"]}}
    context = TimelineTrackContext(20, 10, 10, 1000, 10, 19, 1)
    source = SimpleNamespace(last_metrics=metrics)
    source.timeline_metrics_history = TimelineMetricsHistory()
    if other_frame_result:
        source.timeline_metrics_history.record_payload({"metrics": metrics}, frame_index=0)
    assert not track_type(source).build_slice(context).items


@pytest.mark.parametrize("track_type", [ConfidenceTrack, ClassificationTrack, DetectionTrack])
def test_cv_bucket_anchor_is_a_frame_that_contributed_to_its_value(track_type):
    history = TimelineMetricsHistory()
    history.record_payload({"metrics": {
        "confidence": 0.8, "labels": ["button"],
        "detections": {"objects": 1, "class_names": ["button"]},
    }}, frame_index=1)
    record_id = history.records()[0].record_id
    history.record_payload({"metrics": {"elapsed_ms": 12}}, frame_index=3)
    source = SimpleNamespace(timeline_metrics_history=history)
    context = TimelineTrackContext(100, 10, 0, 0, 0, 99, 1)
    item = track_type(source).build_slice(context).items[0]
    assert item.anchor_frame == 1
    assert item.metadata["record_ids"] == (record_id,)
