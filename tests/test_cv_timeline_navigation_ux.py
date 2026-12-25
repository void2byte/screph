from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QFont, QFontDatabase, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from screen_selector.cv.timeline.settings import TimelineModuleSettings
from screen_selector.cv.timeline.navigation_strip import TimelineNavigationStrip
from screen_selector.cv.timeline.widget import CVAdvancedTimelineWidget


@pytest.fixture
def timeline(qtbot, monkeypatch, tmp_path):
    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.persistence.timeline_selection_state_path",
        lambda: tmp_path / "selection.json",
    )
    owned = []

    def create(**kwargs):
        widget = CVAdvancedTimelineWidget(**kwargs)
        qtbot.addWidget(widget)
        owned.append(widget)
        return widget

    yield create
    for widget in owned:
        widget.cleanup()


def test_frame_number_commits_once_and_preserves_edit_during_playback(timeline, qtbot):
    widget = timeline()
    widget.set_frame_count(120)
    widget.show()
    qtbot.waitExposed(widget)
    spin = widget.frame_badge.frame_spin
    requests = []
    widget.go_to_frame_requested.connect(requests.append)
    spin.setFocus()
    qtbot.waitUntil(spin.hasFocus)
    spin.selectAll()
    QTest.keyClicks(spin, "75")
    assert requests == []

    widget.set_current_frame(4)
    assert spin.text() == "75"
    QTest.keyClick(spin, Qt.Key.Key_Return)
    assert requests == [74]
    assert widget._state.current_frame == 74

    requests.clear()
    widget.set_current_frame(10)
    widget.set_frame_count(4)
    assert requests == []
    assert spin.value() == 4
    widget.set_frame_count(0)
    assert not spin.isEnabled()
    assert spin.value() == 0


def test_navigation_keys_respect_focus_endpoints_and_recording(timeline):
    widget = timeline()
    widget.set_frame_count(10)
    widget.set_current_frame(4)
    widget.show()
    requests = []
    widget.previous_frame_requested.connect(lambda: requests.append("previous"))
    widget.next_frame_requested.connect(lambda: requests.append("next"))
    widget.play_requested.connect(lambda: requests.append("play"))
    canvas = widget.timeline_canvas
    canvas.setFocus()
    QTest.keyClick(canvas, Qt.Key.Key_Left)
    QTest.keyClick(canvas, Qt.Key.Key_Right)
    QTest.keyClick(canvas, Qt.Key.Key_Space)
    assert requests == ["previous", "next", "play"]

    spin = widget.frame_badge.frame_spin
    spin.setFocus()
    QTest.keyClick(spin, Qt.Key.Key_Left)
    QTest.keyClick(spin, Qt.Key.Key_Right)
    assert requests == ["previous", "next", "play"]

    widget.set_current_frame(0)
    assert not widget.transport_bar.previous_button.isEnabled()
    assert not widget.transport_bar.first_button.isEnabled()
    widget.set_current_frame(9)
    assert not widget.transport_bar.next_button.isEnabled()
    assert not widget.transport_bar.last_button.isEnabled()
    widget.set_recording_state("recording")
    widget.retranslate_ui()
    assert not spin.isEnabled()
    assert not widget.transport_bar.play_button.isEnabled()
    canvas.setFocus()
    QTest.keyClick(canvas, Qt.Key.Key_Space)
    assert requests == ["previous", "next", "play"]
    widget.set_recording_state("stopped")
    widget.set_frame_count(0)
    widget.transport_bar.retranslate_ui()
    assert not widget.transport_bar.next_button.isEnabled()
    assert not widget.zoom_controls.zoom_in_button.isEnabled()


def test_roi_keyboard_does_not_activate_hidden_playback_controls(timeline):
    widget = timeline(presentation_mode="roi_analysis")
    widget.set_frame_count(10)
    requests = []
    widget.play_requested.connect(lambda: requests.append("play"))
    widget.last_frame_requested.connect(lambda: requests.append("last"))
    widget.show()
    widget.timeline_canvas.setFocus()
    QTest.keyClick(widget.timeline_canvas, Qt.Key.Key_Space)
    QTest.keyClick(widget.timeline_canvas, Qt.Key.Key_End)
    assert requests == []
    assert "Home/End" not in widget.timeline_canvas.toolTip()
    widget.set_controls_variant("full")
    assert "Home/End" in widget.timeline_canvas.toolTip()


def test_viewport_survives_repeated_count_and_fit_ignores_reset_zoom(timeline):
    widget = timeline(settings=TimelineModuleSettings(default_zoom=4.0))
    widget.set_frame_count(120)
    widget.set_current_frame(20)
    widget.set_zoom_level(6.0)
    widget.timeline_range_scrollbar.setValue(60)
    before = (widget._state.visible_start_frame, widget._state.visible_end_frame)
    widget.set_frame_count(120)
    assert (
        widget._state.visible_start_frame,
        widget._state.visible_end_frame,
    ) == before

    widget.zoom_controls.fit_content_button.click()
    assert widget._state.zoom_level == 1.0
    assert (widget._state.visible_start_frame, widget._state.visible_end_frame) == (
        0,
        119,
    )
    widget.set_current_frame(100)
    assert (widget._state.visible_start_frame, widget._state.visible_end_frame) == (
        0,
        119,
    )


def _wheel(widget, *, delta=-120, modifiers=Qt.KeyboardModifier.NoModifier):
    rect = widget._timeline_rect()
    return QWheelEvent(
        rect.center(),
        QPointF(widget.mapToGlobal(rect.center().toPoint())),
        QPoint(),
        QPoint(0, delta),
        Qt.MouseButton.NoButton,
        modifiers,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )


def test_wheel_anchors_single_visible_frame_and_propagates_at_pan_boundary(timeline):
    widget = timeline()
    widget.set_frame_count(200)
    widget.set_current_frame(1)
    widget.set_zoom_level(32.0)
    widget.set_visible_range(100, 100)
    event = _wheel(
        widget.timeline_canvas, modifiers=Qt.KeyboardModifier.ControlModifier
    )
    QApplication.sendEvent(widget.timeline_canvas, event)
    assert event.isAccepted()
    assert abs(widget.navigation.anchor_frame(0.5) - 100) <= 1
    assert widget._state.current_frame == 1

    widget.fit_to_content()
    event = _wheel(widget.timeline_canvas)
    QApplication.sendEvent(widget.timeline_canvas, event)
    assert not event.isAccepted()


def test_vfr_zoom_anchors_source_time_and_excludes_track_header(timeline):
    from screen_selector.capture.domain.external_sources import MediaSourceSpec
    from screen_selector.capture.domain.media_timing import MediaTimeMap, TimelineTimeMap
    from screen_selector.cv.timeline.state import TimelineBackendSnapshot
    from screen_selector.cv.timeline.time_projection import frame_ratio_for_time_map

    pts = tuple(value * 1_000_000 for value in (*range(0, 101, 10), *range(300, 1901, 200)))
    durations = tuple(b - a for a, b in zip(pts, pts[1:])) + (200_000_000,)
    spec = MediaSourceSpec(kind="video_file", path="vfr.mkv", frame_count=len(pts), fps=10,
                           frame_timing=MediaTimeMap(pts, durations))
    clock = TimelineTimeMap([dict(clip_id=spec.clip_id, asset_id=spec.asset_id,
                                  asset_revision_id=spec.asset_revision_id,
                                  start_frame=0, end_frame=len(pts) - 1)], [spec])
    widget = timeline()
    widget.apply_backend_snapshot(TimelineBackendSnapshot(
        frame_count=len(pts), current_frame=13, time_map=clock, time_map_updated=True))
    widget.fit_to_content()
    assert widget.navigation.anchor_frame(1 / 3) == 13
    widget.navigation.zoom(2, 13, 1 / 3)
    state = widget._state
    assert state.visible_start_frame == 9
    # The pointer was at the source time where frame 13 begins: that boundary stays put.
    assert abs(frame_ratio_for_time_map(clock, state.visible_start_frame,
                                       state.visible_end_frame, 13, edge=True) - 1 / 3) < 0.01

    widget.resize(900, 350)
    widget.show()
    QApplication.processEvents()
    position = widget.timeline_canvas._timeline_rect().center()
    viewports = []
    for surface in (widget.timeline_canvas, widget.track_layer):
        widget.fit_to_content()
        event = QWheelEvent(position, QPointF(surface.mapToGlobal(position.toPoint())),
                            QPoint(), QPoint(0, 120), Qt.MouseButton.NoButton,
                            Qt.KeyboardModifier.ControlModifier, Qt.ScrollPhase.NoScrollPhase, False)
        widget.navigation.handle_wheel(surface, event)
        assert event.isAccepted()
        viewports.append((state.visible_start_frame, state.visible_end_frame))
    assert viewports[0] == viewports[1]


@pytest.mark.parametrize("mode", ["default", "roi_analysis"])
@pytest.mark.parametrize("width,points", [(480, 10), (640, 14)])
def test_compact_layout_fits_content_without_overlap(timeline, mode, width, points):
    font_path = Path("C:/Windows/Fonts/segoeui.ttf")
    if font_path.exists():
        QFontDatabase.addApplicationFont(str(font_path))
    if not QFontDatabase.families():
        pytest.skip("A real font is required for geometry assertions")
    widget = timeline(presentation_mode=mode)
    widget.setFont(QFont("Segoe UI", points))
    widget.set_compact_mode(True)
    widget.set_frame_count(120)
    widget.set_frame_rate(25)
    widget.resize(width, 180)
    widget.show()
    QApplication.processEvents()
    # Resizing back from a wide surface must also restore the wrapped height.
    widget.resize(1200, widget.height())
    QApplication.processEvents()
    widget.resize(width, 180)
    QApplication.processEvents()
    assert widget.width() == width
    header = widget.header_bar
    controls = (widget.frame_badge, widget.zoom_controls, widget.selection_toolbar,
                widget.status_bar)
    assert not any(control.isHidden() for control in controls)
    for control in controls:
        assert header.rect().contains(control.geometry())
        assert control.height() >= control.minimumSizeHint().height()
    for index, control in enumerate(controls):
        for other in controls[index + 1 :]:
            assert not control.geometry().intersects(other.geometry())
    for button in (
        widget.selection_toolbar.add_frame_button,
        widget.selection_toolbar.actions_button,
    ):
        assert widget.selection_toolbar.rect().contains(button.geometry())
        assert button.height() >= button.sizeHint().height()


def test_all_zoom_controls_stop_at_thumbnail_geometry_and_resize_reclamps(timeline, qtbot):
    widget = timeline(settings=TimelineModuleSettings(max_zoom=1000, default_zoom=1000))
    widget.set_frame_count(200)
    widget.resize(640, 260)
    widget.show()
    QApplication.processEvents()
    widget.set_current_frame(100)
    maximum = widget.navigation.maximum_zoom()
    for action in (
        lambda: widget.set_zoom_level(1000),
        widget.zoom_in,
        widget.zoom_controls.reset_action.trigger,
        widget.zoom_controls.fit_current_action.trigger,
        lambda: widget.zoom_controls.zoom_slider.setValue(1000),
        lambda: QApplication.sendEvent(widget.timeline_canvas, _wheel(
            widget.timeline_canvas, delta=960, modifiers=Qt.KeyboardModifier.ControlModifier)),
    ):
        action()
        assert widget._state.zoom_level == pytest.approx(maximum)
        assert widget.navigation.visible_span() >= widget.timeline_canvas.minimum_visible_frame_count()
        assert not widget.zoom_controls.zoom_in_button.isEnabled()
        assert widget._state.current_frame == 100

    widget.resize(1300, widget.height())
    qtbot.waitUntil(lambda: widget._state.zoom_level < maximum)
    assert widget._state.zoom_level == pytest.approx(widget.navigation.maximum_zoom())
    assert widget.zoom_controls._max_zoom == pytest.approx(widget.navigation.maximum_zoom())
    span = widget.navigation.visible_span()
    widget.set_hover_expanded(False)
    QApplication.processEvents()
    assert widget.navigation.visible_span() == span
    widget.set_hover_expanded(True)
    QApplication.processEvents()
    assert widget.navigation.visible_span() == span


@pytest.mark.parametrize("count,width", [(1, 1280), (3, 1280), (15, 640), (1000000, 640)])
def test_filmstrip_samples_are_unique_and_bounded(qtbot, count, width):
    strip = TimelineNavigationStrip()
    qtbot.addWidget(strip)
    strip.resize(width, 60)
    strip.set_frame_count(count)
    strip.set_visible_range(0, count - 1)
    rect = strip._timeline_rect()
    tiles = strip._tile_frames(rect)
    frames = [frame for _, frame in tiles]
    assert frames == sorted(set(frames))
    # Every frame has its own image while its cell can show one; past that
    # one image stands for a run of frames at least a thumbnail wide.
    individual = int(rect.width() // strip._individual_cell_width(rect))
    assert len(frames) <= max(individual, strip.minimum_visible_frame_count() + 1)
    if count <= individual:
        assert frames == list(range(count))
    else:
        edges = [strip._edge_x(frame, bounded=False) for frame in frames]
        assert all(abs(tile.left() - 0.5 - edge) < 0.01 for (tile, _frame), edge in zip(tiles, edges))
        assert all(right.left() - left.left() >= strip._thumbnail_stride(rect) - 0.5
                   for (left, _a), (right, _b) in zip(tiles, tiles[1:]))


def test_filmstrip_deduplicates_dense_vfr_samples_without_scanning_source(qtbot):
    from screen_selector.capture.domain.external_sources import MediaSourceSpec
    from screen_selector.capture.domain.media_timing import MediaTimeMap, TimelineTimeMap

    pts = tuple(value * 1_000_000 for value in (*range(100), *range(10000, 10100)))
    durations = tuple(b - a for a, b in zip(pts, pts[1:])) + (1_000_000,)
    spec = MediaSourceSpec(kind="video_file", path="vfr.mkv", frame_count=len(pts), fps=1000,
                           frame_timing=MediaTimeMap(pts, durations))
    clock = TimelineTimeMap([dict(clip_id=spec.clip_id, asset_id=spec.asset_id,
                                  asset_revision_id=spec.asset_revision_id,
                                  start_frame=0, end_frame=len(pts) - 1)], [spec])
    strip = TimelineNavigationStrip()
    qtbot.addWidget(strip)
    strip.resize(640, 60)
    strip.set_frame_count(len(pts))
    strip.set_time_map(clock)
    frames = [frame for _, frame in strip._tile_frames(strip._timeline_rect())]
    assert len(frames) == len(set(frames))
    assert len(frames) < strip._tile_count(strip._timeline_rect())


@pytest.mark.parametrize("frame", [20, 25, 30])
def test_current_frame_highlight_covers_its_cell_including_viewport_edges(qtbot, frame):
    from PySide6.QtGui import QColor, QImage, QPainter

    strip = TimelineNavigationStrip()
    qtbot.addWidget(strip)
    strip.resize(700, 70)
    strip.set_frame_count(60)
    strip.set_current_frame(frame)
    strip.set_visible_range(20, 30)
    palette = strip.palette()
    palette.setColor(palette.ColorRole.Highlight, QColor(255, 0, 255))
    strip.setPalette(palette)
    cell = strip.frame_marker_rect(frame)
    assert not cell.isEmpty()
    assert strip.frame_at_position(cell.center()) == frame
    assert strip._timeline_rect().contains(cell)
    image = QImage(strip.size(), QImage.Format.Format_RGB32)
    image.fill(QColor("white"))
    painter = QPainter(image)
    strip.render(painter, QPoint())
    painter.end()
    # A visible full-height cell border, rather than only a PTS boundary line.
    pixel = image.pixelColor(int(cell.left() + 1), int(cell.center().y()))
    assert pixel.red() > 180 and pixel.blue() > 180 and pixel.green() < 100


def _viewport(widget):
    return widget._state.visible_start_frame, widget._state.visible_end_frame


def _zoomed(timeline, *, count=120, current=60):
    from screen_selector.cv.timeline.state import TimelineBackendSnapshot

    widget = timeline()
    widget.resize(900, 300)
    widget.show()
    QApplication.processEvents()
    widget.apply_backend_snapshot(TimelineBackendSnapshot(frame_count=count, current_frame=current))
    widget.set_zoom_level(4.0)
    widget.timeline_range_scrollbar.setValue(40)
    assert _viewport(widget)[0] == 40 and widget.navigation.visible_span() < count
    return widget


def test_appended_frames_and_new_revision_keep_zoomed_viewport(timeline):
    from screen_selector.cv.timeline.state import TimelineBackendSnapshot

    widget = _zoomed(timeline)
    before = _viewport(widget)
    span = widget.navigation.visible_span()
    # Capture publishes appended frames as backend snapshots; legacy callers
    # use the count setter. Neither may recentre a view the user positioned.
    for count in (121, 150, 400):
        widget.apply_backend_snapshot(TimelineBackendSnapshot(frame_count=count))
        assert _viewport(widget) == before
    widget.set_frame_count(640)
    QApplication.processEvents()
    assert _viewport(widget) == before
    assert widget.navigation.visible_span() == span
    assert widget._state.zoom_level <= widget.navigation.maximum_zoom()

    # Recording moves the playhead together with the count: the view follows
    # it once it leaves, and only then.
    widget.apply_backend_snapshot(TimelineBackendSnapshot(frame_count=641, current_frame=62))
    assert _viewport(widget) == before
    widget.apply_backend_snapshot(TimelineBackendSnapshot(frame_count=700, current_frame=699))
    followed = _viewport(widget)
    assert followed[0] <= 699 <= followed[1] and followed != before
    widget.navigation.set_viewport(*before)
    widget.set_current_frame(60)
    assert _viewport(widget) == before

    # The Selector token carries the timeline revision. A revision with the
    # same frames is a new generation, not a new place to look at.
    generation = widget.frame_projection.generation
    widget.set_frame_scope(None, source_token=("timeline", 1))
    widget.set_frame_scope(None, source_token=("timeline", 2))
    assert widget.frame_projection.generation > generation
    assert _viewport(widget) == before
    widget.set_frame_scope((40, 50, 60, 500), label="branch", source_token=("timeline", 2))
    filtered = _viewport(widget)
    widget.set_frame_scope((40, 50, 60, 500), label="branch", source_token=("timeline", 3))
    assert _viewport(widget) == filtered
    assert widget._state.current_frame == 60


def test_fitted_view_follows_content_and_disjoint_scope_falls_back_to_all(timeline):
    from screen_selector.cv.timeline.state import TimelineBackendSnapshot

    widget = timeline()
    widget.resize(900, 300)
    widget.show()
    QApplication.processEvents()
    widget.apply_backend_snapshot(TimelineBackendSnapshot(frame_count=120, current_frame=10))
    assert _viewport(widget) == (0, 119)
    widget.apply_backend_snapshot(TimelineBackendSnapshot(frame_count=180))
    assert _viewport(widget) == (0, 179) and widget._state.zoom_level == 1.0
    widget.set_frame_count(90)
    assert _viewport(widget) == (0, 89)

    widget = _zoomed(timeline, count=800)
    start, end = _viewport(widget)
    # Membership changed, but frames the user was looking at are still shown.
    widget.set_frame_scope(tuple(range(0, 800, 2)), label="branch")
    kept = _viewport(widget)
    assert kept[0] <= end and kept[1] >= start
    assert widget.navigation.visible_span() < widget.frame_projection.display_count
    # Nothing of the previous view is shown: the whole new scope is the only
    # honest fallback.
    widget.set_frame_scope((700, 710, 720), label="other")
    assert _viewport(widget) == (700, 720) and widget._state.zoom_level == 1.0
    widget.set_frame_scope((), label="empty")
    assert _viewport(widget) == (0, 0)


def test_hidden_playhead_is_explained_and_left_only_by_explicit_commands(timeline, qtbot):
    widget = timeline()
    widget.set_frame_count(40)
    widget.set_current_frame(11)
    widget.show()
    qtbot.waitExposed(widget)
    toolbar = widget.header_bar.presentation_toolbar
    notice = toolbar.hidden_playhead_button
    assert notice.isHidden()

    seeks, show_all = [], []
    widget.go_to_frame_requested.connect(seeks.append)
    widget.show_all_frames_requested.connect(show_all.append)
    widget.set_frame_scope((2, 9, 20), label="branch")
    # Turning the filter on never moves the playhead.
    assert widget._state.current_frame == 11 and seeks == []
    assert not notice.isHidden()
    assert "12" in notice.text() and "12" in notice.toolTip()
    assert toolbar.nearest_visible_frame_action.isEnabled()
    assert "10" in toolbar.nearest_visible_frame_action.text()
    assert "10" not in widget.timeline_canvas.accessibleDescription()
    assert "3" in widget.timeline_canvas.accessibleDescription()
    assert "40" in widget.timeline_canvas.accessibleDescription()

    # A typed number of a filtered-out frame is refused with the reason.
    spin = widget.frame_badge.frame_spin
    spin.setFocus()
    qtbot.waitUntil(spin.hasFocus)
    spin.selectAll()
    QTest.keyClicks(spin, "15")
    QTest.keyClick(spin, Qt.Key.Key_Return)
    assert seeks == [] and widget._state.current_frame == 11
    assert spin.value() == 12
    assert "15" in widget.frame_badge.rejection_text

    # Stepping the hidden playhead keeps a viewport that already shows its
    # nearest neighbour.
    before = _viewport(widget)
    widget.set_current_frame(12)
    assert _viewport(widget) == before and "13" in notice.text()

    toolbar.show_hidden_frame_action.trigger()
    assert show_all == [True] and seeks == []
    toolbar.nearest_visible_frame_action.trigger()
    assert seeks == [9] and widget._state.current_frame == 9
    assert notice.isHidden()

    widget.set_current_frame(30)
    widget.set_frame_scope((), label="empty")
    assert not notice.isHidden()
    assert not toolbar.nearest_visible_frame_action.isEnabled()
    widget.set_frame_scope(None)
    assert notice.isHidden()


def test_navigation_help_survives_refresh_next_to_track_state(timeline):
    widget = timeline()
    widget.set_frame_count(12)
    widget.set_current_frame(3)
    widget._refresh_ui()
    tooltip = widget.timeline_canvas.toolTip()
    assert "Home/End" in tooltip
    assert widget.track_empty_state_label.text() in tooltip
    widget.set_controls_variant("step_only")
    widget._refresh_ui()
    assert "Home/End" not in widget.timeline_canvas.toolTip()
    assert "Ctrl" in widget.timeline_canvas.toolTip()


def test_marker_commands_name_their_track_and_accept_deferred_selection(timeline):
    from screen_selector.cv.timeline.tracks.models import (
        TimelineTrackDescriptor, TimelineTrackItem, TimelineTrackSlice,
    )

    class Provider:
        def __init__(self, track_id, title, frames):
            self.descriptor = TimelineTrackDescriptor(track_id, title)
            self.frames = frames

        def build_slice(self, context):
            return TimelineTrackSlice(self.descriptor, tuple(
                TimelineTrackItem(frame, frame, "#008800", anchor_frame=frame)
                for frame in self.frames))

    widget = timeline()
    widget.set_frame_count(30)
    widget.set_current_frame(10)
    first = Provider("test.first", "Первая", (2, 20))
    widget._plugin_host.register_track_provider(first)
    widget.refresh_timeline_tracks()
    widget._refresh_ui()
    toolbar = widget.header_bar.presentation_toolbar
    assert widget.track_layer.selected_track_id == "test.first"
    assert "Первая" in toolbar.next_marker.toolTip()
    assert "Первая" in toolbar.previous_marker.accessibleName()

    # The lane does not exist yet: the request waits instead of silently
    # leaving marker navigation on another object.
    assert not widget.select_timeline_track("test.second")
    assert widget.track_layer.selected_track_id == "test.first"
    widget._plugin_host.register_track_provider(Provider("test.second", "Вторая", (5, 25)))
    widget.refresh_timeline_tracks()
    widget._refresh_ui()
    assert widget.track_layer.selected_track_id == "test.second"
    assert "Вторая" in toolbar.next_marker.toolTip()
    seeks = []
    widget.go_to_frame_requested.connect(seeks.append)
    toolbar.next_marker.click()
    assert seeks == [25]
    assert widget.select_timeline_track("test.first")
    assert "Первая" in toolbar.next_marker.toolTip()


def test_annotation_emphasis_follows_source_state_not_translated_text(timeline):
    class Source:
        def frame_annotation_summary(self, frame):
            return "no markup" if frame else "нет имени"

        def frame_has_annotations(self, frame):
            return frame == 0

    widget = timeline()
    widget.set_frame_count(4)
    widget.set_frame_annotation_source(Source())
    # The first label starts like the Russian empty text, the second is an
    # untranslated empty state: only the source decides which one is empty.
    assert widget.frame_has_annotations(0)
    assert not widget.frame_has_annotations(1)
    strip = widget.timeline_canvas
    assert strip._frame_has_annotations(0) and not strip._frame_has_annotations(1)

