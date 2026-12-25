import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent

from screen_selector.cv.timeline.frame_projection import TimelineFrameProjection
from screen_selector.cv.timeline.navigation_strip import TimelineNavigationStrip
from screen_selector.cv.timeline.selection.controller import IntervalSelectionController
from screen_selector.cv.timeline.settings import TimelineModuleSettings
from screen_selector.cv.timeline.time_projection import frame_for_time_ratio, frame_ratio_for_time_map
from screen_selector.cv.timeline.widget import CVAdvancedTimelineWidget


def _ranges(snapshot):
    return tuple((s.interval.normalized_start_frame, s.interval.normalized_end_frame) for s in snapshot.selections)


def test_sparse_projection_retains_exact_ids_and_does_not_expand_holes():
    projection = TimelineFrameProjection(1000000000, (2, 17, 18, 900), 4)
    assert projection.display_count == 4
    assert projection.intersect_ranges(3, 999999999) == ((17, 18), (900, 900))
    assert projection.position_of_frame(16) == 1
    assert projection.neighbor(18, 1) == 900
    assert projection.neighbor(18, -1) == 17
    assert projection.neighbor(900, 1) is None
    assert not projection.contains(19)
    # Each shown frame owns an equal cell; hidden frames take no space.
    for position, frame in enumerate(projection.frames):
        ratio = (position + 0.5) / 4
        assert frame_for_time_ratio(None, 2, 900, ratio, projection=projection) == frame
        assert frame_ratio_for_time_map(None, 2, 900, frame, projection=projection) == ratio
        assert frame_ratio_for_time_map(None, 2, 900, frame, edge=True, projection=projection) == position / 4
        assert frame_ratio_for_time_map(None, 2, 900, frame + 1, edge=True, projection=projection) == (position + 1) / 4


@pytest.mark.parametrize("frames", [(1, 1), (2, 1), (-1,), (10,), (True,)])
def test_projection_rejects_invalid_source_ordinals(frames):
    with pytest.raises(ValueError):
        TimelineFrameProjection(10, frames)


def test_filtered_empty_never_resolves_to_canonical_zero(qtbot):
    strip = TimelineNavigationStrip()
    qtbot.addWidget(strip)
    strip.resize(640, 60)
    strip.set_frame_projection(TimelineFrameProjection(1000, ()))
    strip.set_frame_count(1000)
    assert strip.frame_at_position(strip._timeline_rect().center()) is None
    assert strip._tile_frames(strip._timeline_rect()) == []
    assert strip._build_ruler_ticks(strip._timeline_rect()) == []
    seeks = []
    strip.go_to_frame_requested.connect(seeks.append)
    qtbot.mouseClick(strip, Qt.MouseButton.LeftButton)
    assert seeks == []


def test_sparse_strip_tiles_cells_and_compact_markers_share_projection(qtbot):
    strip = TimelineNavigationStrip()
    qtbot.addWidget(strip)
    strip.resize(750, 70)
    strip.set_frame_projection(TimelineFrameProjection(1000, (2, 17, 18, 900)))
    strip.set_visible_range(2, 900)
    tiles = strip._tile_frames(strip._timeline_rect())
    assert [frame for _, frame in tiles] == [2, 17, 18, 900]
    assert strip.frame_marker_rect(500).isEmpty()
    for rect, frame in tiles:
        assert strip.frame_at_position(rect.center()) == frame
    strip.set_collapsed(True)
    assert [row["frame"] for row in strip.compact_navigation_snapshot()["markers"]] == [2, 17, 18, 900]


def test_sparse_range_gesture_is_one_history_action_and_retains_additive_selection():
    controller = IntervalSelectionController()
    controller.begin_interval(50, False)
    original = controller.commit_interval(50, 60, False)
    controller.begin_interval(2, True)
    controller.preview_interval_ranges(((2, 2), (17, 18), (900, 900)), True)
    result = controller.commit_interval_ranges(((2, 2), (17, 18), (900, 900)), True)
    assert _ranges(result) == ((50, 60), (2, 2), (17, 18), (900, 900))
    assert len({s.selection_id for s in result.selections}) == 4
    assert controller.undo() == original
    assert controller.redo() == result


def test_sparse_active_region_edit_splits_only_target_and_undo_restores_original():
    controller = IntervalSelectionController()
    controller.begin_interval(50, False)
    controller.commit_interval(50, 60, False)
    controller.begin_interval(2, True)
    original = controller.commit_interval(2, 900, True)
    controller.preview_active_interval_ranges(((2, 2), (17, 18), (900, 900)))
    result = controller.commit_active_interval_ranges(((2, 2), (17, 18), (900, 900)))
    assert _ranges(result) == ((50, 60), (2, 2), (17, 18), (900, 900))
    assert result.active.selection_id == original.active.selection_id
    assert controller.undo() == original


def test_cancel_sparse_gesture_restores_committed_selection_without_history():
    controller = IntervalSelectionController()
    controller.begin_interval(50, False)
    original = controller.commit_interval(50, 60, False)
    history = controller.history_entries()
    controller.begin_interval(2, False)
    controller.preview_interval_ranges(((2, 2), (900, 900)), False)
    assert controller.cancel_gesture() == original
    assert controller.history_entries() == history


def test_native_overlay_projects_sparse_bounds_and_hides_excluded_interval(qtbot):
    from screen_selector.cv.timeline.selection_native_overlay import TimelineSelectionNativeOverlay
    from PySide6.QtCore import QRectF
    overlay = TimelineSelectionNativeOverlay()
    qtbot.addWidget(overlay)
    overlay.set_frame_projection(TimelineFrameProjection(1000, (2, 17, 18, 900)))
    overlay.set_visible_range(2, 900)
    overlay.update_timeline_rect(QRectF(0, 0, 600, 60))
    assert overlay._region_to_frames((2, 900)) == (2, 900)
    assert overlay._region_to_frames((2 + 898 / 3, 2 + 898 * 2 / 3)) == (17, 18)
    overlay.set_active_interval(100, 800, False)
    assert overlay.isHidden()
    overlay.set_active_interval(17, 18, False)
    assert overlay._display_active_bounds() == (17, 18)


def test_track_projection_hides_excluded_points_and_restores_original_slices(qtbot):
    from screen_selector.cv.timeline.track_layer import TimelineTrackLayer
    from screen_selector.cv.timeline.tracks.models import TimelineTrackDescriptor, TimelineTrackItem, TimelineTrackSlice
    layer = TimelineTrackLayer()
    qtbot.addWidget(layer)
    source = TimelineTrackSlice(TimelineTrackDescriptor("results", "Results"), (
        TimelineTrackItem(17, 17, "#123456", anchor_frame=17),
        TimelineTrackItem(500, 500, "#123456", anchor_frame=500),
        TimelineTrackItem(0, 999, "#123456", anchor_frame=500),
    ))
    layer.set_track_slices([source])
    layer.set_frame_projection(TimelineFrameProjection(1000, (2, 17, 900)))
    items = layer._track_slices[0].items
    assert [item.anchor_frame for item in items] == [17, None]
    assert (items[1].start_frame, items[1].end_frame) == (2, 900)
    layer.set_frame_projection(TimelineFrameProjection(1000))
    assert layer._track_slices == [source]


@pytest.fixture
def timeline(qtbot, monkeypatch, tmp_path):
    monkeypatch.setattr("screen_selector.cv.timeline.selection.persistence.timeline_selection_state_path",
                        lambda: tmp_path / "selection.json")
    widget = CVAdvancedTimelineWidget(settings=TimelineModuleSettings(presentation_mode="expanded"))
    qtbot.addWidget(widget)
    widget.set_frame_count(10000)
    widget.resize(900, 260)
    widget.show()
    yield widget
    widget.cleanup()


def test_sparse_navigation_zooms_and_scrolls_display_positions(timeline):
    frames = tuple(range(2, 10000, 37))
    timeline.set_frame_scope(frames)
    timeline.set_current_frame(frames[100])
    timeline.set_zoom_level(4)
    span = timeline.navigation.visible_span()
    timeline.timeline_range_scrollbar.setValue(10)
    assert timeline._state.visible_start_frame == frames[10]
    assert timeline._state.visible_end_frame == frames[10 + span - 1]
    assert timeline.navigation.anchor_frame(0) == frames[10]
    timeline.navigation.scroll_to(frames[20])
    assert timeline._state.visible_start_frame == frames[20]
    assert timeline._state.frame_count == 10000
    timeline.fit_to_content()
    assert (timeline._state.visible_start_frame, timeline._state.visible_end_frame) == (frames[0], frames[-1])


def test_drag_on_sparse_strip_selects_only_displayed_frames(timeline):
    timeline.set_frame_scope((2, 17, 18, 900))
    strip = timeline.timeline_canvas
    a, b = strip.frame_marker_rect(2).center(), strip.frame_marker_rect(900).center()
    for event_type, point, button, buttons in (
        (QEvent.Type.MouseButtonPress, a, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton),
        (QEvent.Type.MouseMove, b, Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton),
        (QEvent.Type.MouseButtonRelease, b, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton),
    ):
        event = QMouseEvent(event_type, point, point, button, buttons, Qt.KeyboardModifier.NoModifier)
        strip.event(event)
    snapshot = timeline.get_interval_selection_snapshot()
    assert _ranges(snapshot) == ((2, 2), (17, 18), (900, 900))
    timeline.set_frame_scope((500,))
    assert timeline.get_interval_selection_snapshot() == snapshot
    assert timeline._selection_controller.undo().selections == ()


def test_empty_source_does_not_repeat_geometry_reclamp_timer(timeline):
    from PySide6.QtWidgets import QApplication
    timeline.set_zoom_level(4)
    timeline.set_frame_count(0)
    QApplication.processEvents()
    assert timeline.frame_projection.display_count == 0
    assert not timeline.navigation._geometry_timer.isActive()
