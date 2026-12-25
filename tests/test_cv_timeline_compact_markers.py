"""Collapsed Capture navigation exposes bounded, exact frame landmarks."""
import pytest
from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QFont
from PySide6.QtTest import QTest

from screen_selector.cv.timeline.compact_markers import compact_frame_landmarks
from screen_selector.cv.timeline.navigation_strip import TimelineNavigationStrip
from screen_selector.cv.timeline.widget import CVAdvancedTimelineWidget


class NoThumbnailReads:
    def has_timeline_thumbnail_source(self):
        pytest.fail("Collapsed landmarks must not inspect image/thumbnail sources")

    def schedule_timeline_thumbnail_prepare(self, **_kwargs):
        pass


@pytest.fixture
def strip(qtbot):
    view = TimelineNavigationStrip(NoThumbnailReads())
    qtbot.addWidget(view)
    view.set_collapsed(True)
    view.resize(360, view.sizeHint().height())
    view.show()
    qtbot.waitExposed(view)
    return view


@pytest.mark.parametrize("count", [0, 1, 3, 12])
def test_few_frames_have_distinct_exact_click_targets_and_count(strip, qtbot, count):
    strip.set_frame_count(count)
    strip.set_visible_range(0, max(0, count - 1))
    snapshot = strip.compact_navigation_snapshot()
    assert snapshot["individual"]
    assert len(snapshot["markers"]) == count
    assert str(count) in snapshot["count_text"]
    count_rect = QRectF(*snapshot["count_rect"])
    assert count_rect.width() >= strip.fontMetrics().horizontalAdvance(snapshot["count_text"])
    assert strip.rect().contains(count_rect.toAlignedRect())
    assert strip.height() >= strip.fontMetrics().height() + 8
    requested = []
    strip.go_to_frame_requested.connect(requested.append)
    for marker in snapshot["markers"]:
        qtbot.mouseClick(strip, Qt.MouseButton.LeftButton,
                         pos=QPoint(round(marker["x"]), round(marker["y"])))
    assert requested == list(range(count))
    assert not strip.grab().isNull()


def test_dense_marks_are_bounded_and_zoom_reveals_individual_frames(strip, qtbot):
    strip.set_frame_count(1_000_000)
    strip.set_visible_range(0, 999_999)
    snapshot = strip.compact_navigation_snapshot()
    markers = snapshot["markers"]
    assert not snapshot["individual"]
    assert len(markers) < 24
    assert markers[0]["frame"] == 0 and markers[-1]["frame"] == 999_999
    assert all(right["x"] - left["x"] >= 18 - 1e-9
               for left, right in zip(markers, markers[1:]))
    requested = []
    strip.go_to_frame_requested.connect(requested.append)
    # Displayed samples remain precise even when interpolation would quantize
    # thousands of frames to the same screen pixel.
    for marker in markers:
        qtbot.mouseClick(strip, Qt.MouseButton.LeftButton,
                         pos=QPoint(round(marker["x"]), round(marker["y"])))
    assert requested == [marker["frame"] for marker in markers]
    strip.set_visible_range(500, 504)
    zoomed = strip.compact_navigation_snapshot()
    assert zoomed["frame_count"] == 1_000_000
    assert zoomed["individual"]
    assert [marker["frame"] for marker in zoomed["markers"]] == list(range(500, 505))
    for marker in zoomed["markers"]:
        assert strip.frame_at_position(QPointF(marker["x"], marker["y"])) == marker["frame"]


def test_count_label_does_not_seek(strip, qtbot):
    strip.set_frame_count(3)
    requests = []
    strip.go_to_frame_requested.connect(requests.append)
    label = QRectF(*strip.compact_navigation_snapshot()["count_rect"])
    qtbot.mouseClick(strip, Qt.MouseButton.LeftButton, pos=label.center().toPoint())
    assert requests == []


@pytest.mark.parametrize("count", [16, 19, 50, 71, 1000])
def test_sampling_does_not_overlap_the_last_endpoint(count):
    width = 180.0
    result = compact_frame_landmarks(0, count - 1, width)
    assert result.frames[0] == 0 and result.frames[-1] == count - 1
    positions = [frame / (count - 1) * width for frame in result.frames]
    assert all(right - left >= 18 - 1e-9 for left, right in zip(positions, positions[1:]))


def test_compact_mouse_drag_preserves_additive_interval_selection(strip, qtbot):
    strip.set_frame_count(5)
    strip.set_visible_range(0, 4)
    markers = strip.compact_navigation_snapshot()["markers"]
    start, end = markers[1], markers[3]
    a, b = QPoint(round(start["x"]), round(start["y"])), QPoint(round(end["x"]), round(end["y"]))
    intervals, seeks = [], []
    strip.interval_selection_finished.connect(lambda first, last, additive: intervals.append((first, last, additive)))
    strip.go_to_frame_requested.connect(seeks.append)
    QTest.mousePress(strip, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier, a)
    QTest.mouseMove(strip, b)
    QTest.mouseRelease(strip, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier, b)
    assert intervals == [(1, 3, True)]
    assert seeks == []


def test_collapsed_keyboard_navigation_and_large_font_remain_usable(qtbot, monkeypatch, tmp_path):
    monkeypatch.setattr("screen_selector.cv.timeline.selection.persistence.timeline_selection_state_path",
                        lambda: tmp_path / "selection.json")
    widget = CVAdvancedTimelineWidget()
    qtbot.addWidget(widget)
    try:
        widget.set_frame_count(3)
        widget.set_hover_expanded(False)
        font = QFont(widget.timeline_canvas.font())
        font.setPointSize(18)
        widget.timeline_canvas.setFont(font)
        widget.resize(640, 200)
        widget.show()
        qtbot.waitExposed(widget)
        canvas = widget.timeline_canvas
        canvas.setFocus()
        qtbot.waitUntil(canvas.hasFocus)
        requests = []
        widget.next_frame_requested.connect(lambda: requests.append("next"))
        QTest.keyClick(canvas, Qt.Key.Key_Right)
        assert requests == ["next"]
        snapshot = canvas.compact_navigation_snapshot()
        assert snapshot["collapsed"] and len(snapshot["markers"]) == 3
        assert canvas.height() >= canvas.fontMetrics().height() + 8
        assert "3" in canvas.accessibleDescription()
    finally:
        widget.cleanup()
