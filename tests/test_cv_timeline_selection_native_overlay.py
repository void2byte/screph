import pytest
from types import SimpleNamespace

from PySide6.QtCore import QPoint, QRectF
from PySide6.QtWidgets import QApplication

from screen_selector.cv.timeline.selection_native_overlay import (
    TimelineSelectionNativeOverlay,
)


_APP = QApplication.instance() or QApplication([])


def test_overlay_builds_one_plot_on_the_first_nonempty_draft(qtbot):
    from screen_selector.cv.timeline.selection.region_backend import (
        build_timeline_selection_region_backend,
    )

    backend = build_timeline_selection_region_backend()
    overlay = TimelineSelectionNativeOverlay()
    qtbot.addWidget(overlay)
    overlay.update_timeline_rect(QRectF(12, 0, 320, 24))
    overlay.set_active_interval(0, 0, True)
    overlay.set_frame_count(12)
    overlay.set_visible_range(2, 10)
    overlay.set_active_interval(None, None, False)
    assert overlay._plot_widget is None

    overlay.set_active_interval(4, 7, True)
    plot = overlay._plot_widget
    assert plot.geometry() == overlay.rect()
    assert isinstance(overlay._region_item, backend.native_region_item_class())
    assert overlay._region_to_frames(overlay._region_item.getRegion()) == (4, 7)
    assert not overlay._region_item.movable
    overlay.set_active_interval(None, None, False)
    assert overlay.isHidden()
    overlay.set_active_interval(5, 6, False)
    assert overlay._plot_widget is plot
    assert overlay._region_item.movable


def test_native_selection_overlay_updates_interval_without_attribute_error():
    overlay = TimelineSelectionNativeOverlay()
    overlay.set_frame_count(12)
    overlay.set_visible_range(0, 11)
    overlay.update_timeline_rect(QRectF(0.0, 0.0, 320.0, 24.0))

    overlay.set_active_interval(2, 5, False)
    overlay.set_active_interval(3, 7, True)

    assert overlay._region_item is not None
    assert tuple(int(round(value)) for value in overlay._region_item.getRegion()) == (
        3,
        7,
    )
    assert overlay._region_item.movable is False


@pytest.mark.parametrize("interval", [(2, 8), (80, 90)])
def test_offscreen_active_overlay_is_hidden_until_viewport_reaches_it(qtbot, interval):
    overlay = TimelineSelectionNativeOverlay()
    qtbot.addWidget(overlay)
    overlay.update_timeline_rect(QRectF(0.0, 0.0, 320.0, 24.0))
    overlay.set_frame_count(100)
    overlay.set_visible_range(40, 60)

    overlay.set_active_interval(*interval, False)

    assert overlay.isHidden()
    overlay.set_visible_range(*interval)
    assert not overlay.isHidden()
    overlay.set_visible_range(40, 60)
    assert overlay.isHidden()


def test_vfr_native_handles_share_axis_and_preserve_offscreen_inclusive_boundary(qtbot):
    from screen_selector.cv.timeline.time_projection import frame_ratio_for_time_map
    timestamps, durations = (0, 100, 400, 900, 1000), (100, 300, 500, 100, 200)
    time_map = SimpleNamespace(frame_count=5, frame_timing=lambda frame: SimpleNamespace(
        timeline_timestamp_ns=timestamps[frame], duration_ns=durations[frame]))
    overlay = TimelineSelectionNativeOverlay()
    qtbot.addWidget(overlay)
    overlay.update_timeline_rect(QRectF(0, 0, 330, 24))
    overlay.set_frame_count(5)
    overlay.set_time_map(time_map)
    overlay.set_visible_range(1, 4)
    overlay.set_active_interval(0, 3, False)
    region = overlay._region_item.getRegion()
    assert region[0] < 1  # The real left boundary remains outside the viewport.
    assert overlay._region_to_frames(region) == (0, 3)
    assert overlay._frame_to_x(3) / overlay.width() == pytest.approx(
        frame_ratio_for_time_map(time_map, 1, 4, 3))
    finished = []
    overlay.region_change_finished.connect(lambda start, end: finished.append((start, end)))
    overlay._region_item.setRegion([region[0], overlay._plot_value_for_frame(4)])
    overlay._on_region_change_finished()
    assert finished[-1] == (0, 4)
    overlay.set_visible_range(0, 4)
    assert overlay._region_to_frames(overlay._region_item.getRegion()) == (0, 3)


def test_canvas_projects_existing_native_handles_when_time_map_changes(qtbot):
    from screen_selector.cv.timeline.timeline_canvas import TimelineCanvas
    from screen_selector.cv.timeline.selection.models import (TimelineInterval,
        TimelineIntervalSelection, TimelineSelectionSnapshot)
    from screen_selector.cv.timeline.selection.region_backend import build_timeline_selection_region_backend
    canvas = TimelineCanvas()
    qtbot.addWidget(canvas)
    canvas.resize(330, 56)
    canvas.set_frame_count(5)
    canvas.set_selection_region_backend(build_timeline_selection_region_backend())
    selected = TimelineIntervalSelection(TimelineInterval(1, 3), selection_id="vfr")
    canvas.set_interval_selection(TimelineSelectionSnapshot((selected,), selected))
    time_map = SimpleNamespace(frame_count=5, frame_timing=lambda frame: SimpleNamespace(
        timeline_timestamp_ns=(0, 100, 400, 900, 1000)[frame], duration_ns=200))
    canvas.set_time_map(time_map)
    overlay = canvas._native_selection_overlay
    assert overlay._region_to_frames(overlay._region_item.getRegion()) == (1, 3)
    rect = canvas._timeline_rect()
    assert overlay._frame_to_x(3) / overlay.width() == pytest.approx(
        (canvas._x_from_frame(3) - rect.left()) / rect.width())


def test_native_region_mask_follows_resize_and_track_header_inset(qtbot):
    overlay = TimelineSelectionNativeOverlay()
    qtbot.addWidget(overlay)
    overlay.update_timeline_rect(QRectF(12, 0, 100, 24))
    overlay.set_frame_count(100)
    overlay.set_visible_range(0, 99)
    overlay.set_active_interval(42, 71, False)
    overlay.update_timeline_rect(QRectF(96, 0, 992, 24))
    assert overlay.mask().contains(QPoint(round(overlay._frame_to_x(42)), 10))
    assert overlay.mask().contains(QPoint(round(overlay._frame_to_x(71)), 10))
    assert not overlay.mask().contains(QPoint(20, 10))
