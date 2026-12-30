"""Frames own whole cells; the ruler names the boundary between two of them."""

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QColor, QFontMetrics, QMouseEvent

from screen_selector.cv.timeline.agent_marks import TimelineAgentMark
from screen_selector.cv.timeline.frame_projection import TimelineFrameProjection
from screen_selector.cv.timeline.navigation_strip import TimelineNavigationStrip
from screen_selector.cv.timeline.track_layer import TimelineTrackLayer
from screen_selector.cv.timeline.tracks.builtin.media_clip_track import MediaClipTrack
from screen_selector.cv.timeline.tracks.models import TimelineTrackContext
from screen_selector.cv.timeline.widget import CVAdvancedTimelineWidget


def _mouse(canvas, kind, x, y):
    point = QPointF(x, y)
    canvas.event(QMouseEvent(kind, point, point, Qt.MouseButton.LeftButton,
                            Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))


def _click(canvas, x, y):
    _mouse(canvas, QEvent.Type.MouseButtonPress, x, y)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, x, y)


def _strip(qtbot, count, visible, width=640):
    strip = TimelineNavigationStrip()
    qtbot.addWidget(strip)
    strip.resize(width, 60)
    strip.set_frame_count(count)
    strip.set_visible_range(*visible)
    return strip


@pytest.fixture
def timeline(qtbot, monkeypatch, tmp_path):
    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.persistence.timeline_selection_state_path",
        lambda: tmp_path / "selection.json",
    )
    owned = []

    def create(count, **kwargs):
        widget = CVAdvancedTimelineWidget(**kwargs)
        qtbot.addWidget(widget)
        owned.append(widget)
        widget.resize(900, 320)
        widget.set_frame_count(count)
        widget._state.can_scrub = True
        # The ruler exists in the expanded strip only.
        widget.set_compact_mode(False)
        widget.set_hover_expanded(True)
        widget.show()
        qtbot.waitExposed(widget)
        assert not widget.timeline_canvas._collapsed
        return widget

    yield create
    for widget in owned:
        widget.cleanup()


def test_cells_fill_the_strip_and_each_number_stands_above_its_own_frame(qtbot):
    strip = _strip(qtbot, 6, (0, 5))
    rect = strip._timeline_rect()
    cells = [strip.frame_marker_rect(frame) for frame in range(6)]
    # Whole cells from edge to edge: the first and the last frame are not cut.
    assert cells[0].left() == pytest.approx(rect.left()) and cells[-1].right() == pytest.approx(rect.right())
    assert all(cell.width() == pytest.approx(rect.width() / 6) for cell in cells)
    assert all(left.right() == pytest.approx(right.left()) for left, right in zip(cells, cells[1:]))
    tiles = strip._tile_frames(rect)
    assert [frame for _tile, frame in tiles] == list(range(6))
    for (tile, frame), cell in zip(tiles, cells):
        assert tile.center().x() == pytest.approx(cell.center().x())
        assert cell.left() <= tile.left() and tile.right() <= cell.right()
        assert strip.frame_at_position(tile.center()) == frame
        assert strip._x_from_frame(frame) == pytest.approx(cell.center().x())
    ticks = {frame: x for frame, x, _major, _label in strip._build_ruler_ticks(rect)}
    assert all(ticks[frame] == pytest.approx(cells[frame].left()) for frame in ticks)
    labels = strip._visible_ruler_labels(rect, QFontMetrics(strip.font()))
    assert len(labels) == 6
    for (tick_x, _text, label_rect), cell in zip(labels, cells):
        # The number begins at the frame's left boundary and stays in its cell.
        assert tick_x == pytest.approx(cell.left())
        assert cell.left() <= label_rect.left() < cell.center().x()


def test_ruler_names_a_boundary_and_a_thumbnail_names_a_frame(qtbot):
    strip = _strip(qtbot, 6, (0, 5))
    rect = strip._timeline_rect()
    seeks, boundaries = [], []
    strip.go_to_frame_requested.connect(seeks.append)
    strip.insertion_cursor_requested.connect(lambda gap, frame: boundaries.append((gap, frame)))
    ruler_y, tile_y = rect.top() + 4, rect.top() + strip._ruler_height() + 12
    cell = strip.frame_marker_rect(2)

    _click(strip, cell.center().x(), tile_y)
    assert seeks == [2] and boundaries == []
    seeks.clear()
    # Near the right edge of frame 2: the boundary between 2 and 3, frame 2 is shown.
    _click(strip, cell.right() - 6, ruler_y)
    # Just past that edge it is still the same boundary.
    _click(strip, cell.right() + 6, ruler_y)
    # The left half of frame 2 belongs to the boundary before it.
    _click(strip, cell.left() + 6, ruler_y)
    assert seeks == []
    assert boundaries == [(3, 2), (3, 2), (3, 2), (3, 2), (2, 1), (2, 1)]
    boundaries.clear()
    # Before the very first frame there is no left frame: the first one is shown.
    _click(strip, rect.left() + 2, ruler_y)
    _click(strip, rect.right() - 2, ruler_y)
    assert boundaries == [(0, 0), (0, 0), (6, 5), (6, 5)]


class _Clips:
    def get_timeline_media_clips(self):
        return [dict(clip_id=str(i), source_index=i, start_frame=i, end_frame=i) for i in range(326)]


@pytest.mark.parametrize("width", [951, 1151, 1500, 1920])
def test_dense_strip_and_media_lane_activate_the_same_cell_once(timeline, width):
    widget = timeline(326, frame_source=_Clips())
    widget.resize(width, 320)
    strip, layer = widget.timeline_canvas, widget.track_layer
    activations, gaps = [], []
    widget.frame_activated.connect(activations.append)
    strip.insertion_cursor_requested.connect(lambda *args: gaps.append(args))
    for start, end in [(0, 325), (100, 159)]:
        widget.set_current_frame(129)
        widget.set_visible_range(start, end)
        _, _, lane = layer._media_clip_layout()
        assert lane.left() == strip._timeline_rect().left()
        assert lane.width() == strip._timeline_rect().width()
        strip_y = strip._selection_overlay_rect().center().y()
        for frame in range(start, end + 1):
            point = QPointF(round(strip.frame_marker_rect(frame).center().x()), lane.center().y())
            assert layer._hit_test_item(point).item.anchor_frame == frame
        for frame in range(127, 133):
            x = round(strip.frame_marker_rect(frame).center().x())
            for surface, y in [(strip, strip_y), (layer, lane.center().y())]:
                widget.set_current_frame(129)
                activations.clear()
                _click(surface, x, y)
                assert activations == [frame], (surface, x, frame)
                assert not gaps
        tile, first = strip._tile_frames(strip._timeline_rect())[1]
        frame = strip.frame_at_position(tile.center())
        # On the densest view the tile represents a different frame. With
        # 60 frames its centre may still lie in the first cell of the run.
        if start == 0:
            assert frame != first
        activations.clear()
        _click(strip, tile.center().x(), strip_y)
        assert activations == [frame]


def test_media_clip_uses_first_visible_frame_even_when_its_start_is_filtered(qtbot):
    class Clips:
        def get_timeline_media_clips(self):
            return [dict(clip_id=str(i), source_index=i, start_frame=i * 4, end_frame=i * 4 + 3)
                    for i in range(326)]

    layer = TimelineTrackLayer()
    qtbot.addWidget(layer)
    layer.resize(1151, 60)
    context = TimelineTrackContext(1304, 25, 2, 0, 2, 1303, 1)
    layer.set_visible_range(2, 1303)
    layer.set_track_slices([MediaClipTrack(Clips()).build_slice(context)])
    shown = tuple(i for i in range(2, 1304, 2) if i != 520)
    layer.set_frame_projection(TimelineFrameProjection(1304, shown))
    _, _, lane = layer._media_clip_layout()
    seeks, choices, menus, picks = [], [], [], []
    layer.go_to_frame_requested.connect(seeks.append)
    layer.track_item_clicked.connect(lambda _, data: choices.append(data["clip_id"]))
    layer.track_item_context_menu_requested.connect(lambda _, data, pos: menus.append(data["clip_id"]))
    layer.frames_picked.connect(lambda first, last, mods: picks.append((first, last)))
    for tool in ("selection", "navigation"):
        layer.set_interaction_tool(tool)
        for frame in (2, 6, 522, 1302):
            pos = QPointF(layer._frame_to_x(frame, lane), lane.center().y()).toPoint()
            qtbot.mouseClick(layer, Qt.MouseButton.LeftButton, pos=pos)
        assert seeks == [2, 4, 522, 1300] and choices == ["0", "1", "130", "325"]
        seeks.clear()
        choices.clear()
    pos = QPointF(layer._frame_to_x(526, lane), lane.center().y()).toPoint()
    qtbot.mouseClick(layer, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier, pos=pos)
    assert picks == [(524, 526)] and not seeks
    qtbot.mouseClick(layer, Qt.MouseButton.RightButton, pos=pos)
    assert menus == ["131"] and seeks == [524]


def test_only_dragging_a_visible_cursor_moves_the_boundary(timeline):
    widget = timeline(326)
    widget.set_live_hover_preview(True)
    widget.set_current_frame(129)
    widget.set_visible_range(0, 325)
    strip = widget.timeline_canvas
    activations, seeks, gaps = [], [], []
    widget.frame_activated.connect(activations.append)
    widget.go_to_frame_requested.connect(seeks.append)
    strip.insertion_cursor_requested.connect(lambda gap, frame: gaps.append((gap, frame)))
    x, y = strip.gap_x(130), strip._selection_overlay_rect().center().y()
    for offset in (-5, 0, 5):
        widget.set_current_frame(129)
        widget.set_insertion_cursor(130, accent="gap")
        activations.clear()
        seeks.clear()
        _mouse(strip, QEvent.Type.MouseButtonPress, x + offset, y)
        _mouse(strip, QEvent.Type.MouseMove, x + offset + 1, y)
        assert not activations and not seeks and not gaps
        _mouse(strip, QEvent.Type.MouseButtonRelease, x + offset, y)
        assert activations == seeks == [strip.frame_at_position(QPointF(x + offset, y))]

    widget.set_current_frame(129)
    widget.set_insertion_cursor(130, accent="gap")
    activations.clear()
    seeks.clear()
    target = strip.gap_x(150)
    _mouse(strip, QEvent.Type.MouseButtonPress, x, y)
    _mouse(strip, QEvent.Type.MouseMove, target, y)
    _mouse(strip, QEvent.Type.MouseButtonRelease, target, y)
    assert activations == [] and seeks == [149]
    assert gaps and set(gaps) == {(150, 149)}
    assert widget.insertion_cursor()["accent"] == "gap"


def test_visible_cursor_does_not_consume_agent_mark_or_modified_pick(qtbot):
    strip = _strip(qtbot, 326, (0, 325))
    strip.set_insertion_cursor(130, "gap")
    strip.set_agent_marks([TimelineAgentMark("agent", 129, "A", "Agent")])
    marks, picks, gaps = [], [], []
    strip.agent_mark_activated.connect(marks.append)
    strip.frames_picked.connect(lambda *args: picks.append(args))
    strip.insertion_cursor_requested.connect(lambda *args: gaps.append(args))
    point = strip.placed_agent_marks()[0].rect.center().toPoint()
    assert abs(strip.gap_x(130) - point.x()) <= 5
    qtbot.mouseClick(strip, Qt.MouseButton.LeftButton, pos=point)
    ctrl = Qt.KeyboardModifier.ControlModifier
    qtbot.mouseClick(strip, Qt.MouseButton.LeftButton, ctrl, pos=point)
    assert marks == ["agent"] and picks == [(129, 129, ctrl)] and not gaps


def test_cursor_follows_the_frame_and_holds_a_chosen_boundary(timeline):
    widget = timeline(8)
    strip = widget.timeline_canvas
    changes, seeks = [], []
    widget.insertion_cursor_changed.connect(lambda gap, accent: changes.append((gap, accent)))
    widget.go_to_frame_requested.connect(seeks.append)
    rect = strip._timeline_rect()
    ruler_y, tile_y = rect.top() + 4, rect.top() + strip._ruler_height() + 12

    # A frame is always followed by the cursor at its right edge.
    assert widget.insertion_cursor() == {"gap": 1, "accent": "frame", "frame": 0, "frame_count": 8}
    _click(strip, strip._x_from_frame(3), tile_y)
    assert seeks == [3]
    assert widget.insertion_cursor() == {"gap": 4, "accent": "frame", "frame": 3, "frame_count": 8}

    # The ruler puts the accent on the boundary and shows the frame left of it.
    _click(strip, strip.frame_marker_rect(6).left() + 3, ruler_y)
    assert seeks[-1] == 5
    assert widget.insertion_cursor() == {"gap": 6, "accent": "gap", "frame": 5, "frame_count": 8}
    assert strip.cursor_presentation()["cursor_x"] == pytest.approx(strip.frame_marker_rect(5).right())
    # A repeated publication of the same frame keeps the chosen boundary.
    widget.set_current_frame(5)
    widget._refresh_current_frame_ui()
    assert widget.insertion_cursor()["accent"] == "gap"

    # The same frame chosen by its thumbnail takes the accent back.
    _click(strip, strip._x_from_frame(5), tile_y)
    assert widget.insertion_cursor() == {"gap": 6, "accent": "frame", "frame": 5, "frame_count": 8}

    # Before the first frame: the first frame is shown, the cursor stays left of it.
    _click(strip, rect.left() + 2, ruler_y)
    assert seeks[-1] == 0
    assert widget.insertion_cursor() == {"gap": 0, "accent": "gap", "frame": 0, "frame_count": 8}
    assert strip.cursor_presentation()["cursor_x"] == pytest.approx(strip.frame_marker_rect(0).left())

    # Any other change of the current frame names that frame again.
    widget.set_current_frame(2)
    assert widget.insertion_cursor() == {"gap": 3, "accent": "frame", "frame": 2, "frame_count": 8}
    # An owner may place the cursor next to the current frame without seeking.
    seeks.clear()
    widget.set_insertion_cursor(3, accent="gap")
    assert seeks == [] and widget.insertion_cursor()["accent"] == "gap"
    widget.set_insertion_cursor(7, accent="gap")  # not next to the current frame
    assert widget.insertion_cursor() == {"gap": 3, "accent": "frame", "frame": 2, "frame_count": 8}
    assert changes[-1] == (3, "frame")
    assert ("gap" in {accent for _gap, accent in changes})


def test_blocked_navigation_keeps_the_cursor(timeline):
    widget = timeline(8)
    strip = widget.timeline_canvas
    widget.set_current_frame(4)
    widget.set_recording_state("recording")
    rect = strip._timeline_rect()
    _click(strip, strip.frame_marker_rect(1).right(), rect.top() + 4)
    assert widget.insertion_cursor() == {"gap": 5, "accent": "frame", "frame": 4, "frame_count": 8}


def test_boundary_between_shown_frames_of_a_filtered_view(qtbot):
    strip = TimelineNavigationStrip()
    qtbot.addWidget(strip)
    strip.resize(750, 70)
    strip.set_frame_projection(TimelineFrameProjection(1000, (2, 17, 18, 900)))
    strip.set_visible_range(2, 900)
    rect = strip._timeline_rect()
    boundaries = []
    strip.insertion_cursor_requested.connect(lambda gap, frame: boundaries.append((gap, frame)))
    ruler_y = rect.top() + 4
    for frame in (2, 17, 18, 900):
        _click(strip, strip.frame_marker_rect(frame).right() - 3, ruler_y)
    _click(strip, rect.left() + 2, ruler_y)
    # A new frame goes right after the shown frame left of the boundary.
    assert boundaries[0::2] == [(3, 2), (18, 17), (19, 18), (901, 900), (2, 2)]
    strip.set_current_frame(17)
    strip.set_insertion_cursor(18, "gap")
    assert strip.cursor_presentation()["cursor_x"] == pytest.approx(strip.frame_marker_rect(17).right())
    # The boundary after the last shown frame is drawn at its right edge.
    strip.set_insertion_cursor(901, "gap")
    assert strip.gap_x(901) == pytest.approx(rect.right())
    assert strip.gap_x(950) is None


def _highlight_share(image, x, top, bottom, color):
    hits = 0
    # The strip reports logical positions, grab() stores physical pixels.
    scale = image.devicePixelRatio()
    first, last = int(top * scale), int(bottom * scale)
    for y in range(first, last):
        pixel = QColor(image.pixel(int(x * scale), y))
        hits += (abs(pixel.red() - color.red()) + abs(pixel.green() - color.green())
                 + abs(pixel.blue() - color.blue())) < 60
    return hits / max(1, last - first)


def test_accent_is_drawn_on_the_cursor_or_on_the_frame(qtbot):
    strip = _strip(qtbot, 6, (0, 5))
    strip.set_current_frame(2)
    strip.set_visible_range(0, 5)
    strip.show()
    qtbot.waitExposed(strip)
    rect = strip._timeline_rect()
    highlight = strip.palette().highlight().color()
    tiles_top, tiles_bottom = rect.top() + strip._ruler_height() + 4, rect.bottom() - 4

    strip.set_insertion_cursor(3, "frame")
    presentation = strip.cursor_presentation()
    cursor_x = round(presentation["cursor_x"])
    framed = strip.grab().toImage()
    strip.set_insertion_cursor(3, "gap")
    gapped = strip.grab().toImage()
    # With the accent on the boundary the cursor crosses the thumbnails...
    assert _highlight_share(gapped, cursor_x, tiles_top, tiles_bottom, highlight) > 0.9
    # ...and with the accent on the frame it stays a mark in the ruler.
    assert _highlight_share(framed, cursor_x, tiles_top, tiles_bottom, highlight) < 0.5
    left = round(presentation["cell"][0]) + 1
    assert _highlight_share(framed, left, tiles_top, tiles_bottom, highlight) > 0.9
    assert _highlight_share(gapped, left, tiles_top, tiles_bottom, highlight) < 0.5
