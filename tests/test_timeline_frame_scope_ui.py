"""Sparse presentation keeps Capture ordinals at every public UI boundary."""
import pytest
from PySide6.QtCore import QObject, QPoint, Qt
from PySide6.QtGui import QColor, QImage, QPixmap

from screen_selector.cv.timeline.settings import TimelineModuleSettings
from screen_selector.cv.timeline.widget import CVAdvancedTimelineWidget
from screen_selector.cv.timeline.selection.models import (
    TimelineInterval, TimelineIntervalSelection, TimelineSelectionSnapshot,
)
from screen_selector.cv.timeline.track_item_menu import timeline_menu_scope


class Frames(QObject):
    def get_frame_count(self):
        return 1000

    def get_timeline_preview_source(self, frame):
        image = QImage(16, 9, QImage.Format.Format_RGB32)
        image.fill(QColor.fromHsv(frame * 31 % 360, 160, 180))
        return image

    def get_frame(self, frame):
        return QPixmap.fromImage(self.get_timeline_preview_source(frame))


@pytest.fixture
def scoped(qtbot, monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr("screen_selector.cv.timeline.selection.persistence.timeline_selection_state_path",
                        lambda: tmp_path / "selection.json")
    widget = CVAdvancedTimelineWidget(settings=TimelineModuleSettings(presentation_mode="expanded"),
                                     frame_source=Frames())
    qtbot.addWidget(widget)
    widget.resize(900, 280)
    widget.show()
    widget.set_frame_count(1000)
    widget.set_current_frame(400)
    widget.set_frame_scope((2, 17, 900), label="Login", source_token=1)
    qtbot.waitExposed(widget)
    qtbot.mouseMove(widget.header_bar, QPoint(1, 1))
    yield widget
    widget.cleanup()


def test_sparse_click_hover_and_transport_keep_original_ids(scoped, qtbot, tmp_path):
    widget = scoped
    assert widget._state.current_frame == 400
    strip = widget.timeline_canvas
    assert [frame for _rect, frame in strip._tile_frames(strip._timeline_rect())] == [2, 17, 900]
    navigated = []
    widget.go_to_frame_requested.connect(navigated.append)
    qtbot.mouseClick(strip, Qt.MouseButton.LeftButton, pos=strip.frame_marker_rect(17).center().toPoint())
    assert navigated == [17] and widget._state.current_frame == 17
    assert widget.grab().save(str(tmp_path / "sparse-timeline.png"))
    widget.transport_bar.next_button.click()
    widget.transport_bar.previous_button.click()
    widget.transport_bar.first_button.click()
    widget.transport_bar.last_button.click()
    assert navigated == [17, 900, 17, 2, 900]
    qtbot.wait(50)  # The header drops its notice of the hidden frame and may fold into one row.
    qtbot.mouseMove(strip, strip.frame_marker_rect(2).center().toPoint())
    qtbot.waitUntil(lambda: widget._hover_preview._image is not None)
    assert widget._hover_preview._frame == 2
    assert widget._hover_preview.popup.caption.text() == "Кадр 3"
    assert widget._state.current_frame == 900
    widget._on_canvas_go_to_frame_requested(5)
    assert navigated[-1] == 900


def test_scope_switch_keeps_selection_and_marks_hidden_selected_frames(scoped):
    widget = scoped
    interval = TimelineIntervalSelection(TimelineInterval(15, 19), selection_id="keep")
    snapshot = TimelineSelectionSnapshot((interval,), interval)
    widget.apply_interval_selection_snapshot(snapshot)
    assert widget.selection_summary.hidden_label.text() == "Выбрано вне вида: 4"
    assert not widget.selection_summary.hidden_label.isHidden()
    old_scope = timeline_menu_scope(widget, 17)
    widget.set_frame_scope((2, 20, 900), source_token=1)
    assert timeline_menu_scope(widget, 17) != old_scope
    assert widget.get_interval_selection_snapshot() == snapshot
    widget.set_frame_scope(None)
    assert widget.selection_summary.hidden_label.isHidden()
    assert widget.get_interval_selection_snapshot() == snapshot


def test_hidden_frames_are_named_in_the_header_and_on_the_strip(scoped, qtbot):
    widget = scoped
    notice = widget.header_bar.presentation_toolbar.hidden_frames_button
    requests = []
    widget.show_all_frames_requested.connect(requests.append)
    assert not notice.isHidden() and "997" in notice.text()
    assert "разметкой" in notice.toolTip()
    gaps = widget.timeline_canvas.hidden_gaps()
    assert [count for _x, count in gaps] == [2, 14, 882, 99]
    assert [x for x, _count in gaps] == sorted(x for x, _count in gaps)
    qtbot.mouseClick(notice, Qt.MouseButton.LeftButton)
    assert requests == [True]
    widget.set_frame_scope(None)
    assert notice.isHidden() and widget.timeline_canvas.hidden_gaps() == ()


def test_empty_scope_and_count_change_are_fail_closed(scoped, qtbot):
    widget = scoped
    changes = []
    widget.playback_frame_filter_changed.connect(changes.append)
    widget.set_frame_scope((), source_token=2)
    assert widget.frame_projection.display_count == 0
    assert changes[-1] == ()
    assert not widget.transport_bar.next_button.isEnabled()
    strip = widget.timeline_canvas
    assert strip._tile_frames(strip._timeline_rect()) == []
    qtbot.mouseMove(strip, QPoint(strip.width() // 2, strip.height() // 2))
    qtbot.wait(120)
    assert not widget._hover_preview.popup.isVisible()
    widget.set_frame_scope((2, 17, 900), source_token=3)
    widget.set_frame_count(10)
    assert widget.frame_projection.frames == (2,)
    assert changes[-1] == ((2, 2),)
    widget.set_frame_count(1000)
    assert widget.frame_projection.frames == (2, 17, 900)
    assert changes[-1] == ((2, 2), (17, 17), (900, 900))


def test_membership_change_with_same_bounds_dismisses_old_preview(scoped, qtbot):
    widget = scoped
    strip = widget.timeline_canvas
    qtbot.mouseMove(strip, strip.frame_marker_rect(17).center().toPoint())
    qtbot.waitUntil(lambda: widget._hover_preview._image is not None)
    generation = widget._thumbnail_visible_signature_value()
    widget.set_frame_scope((2, 20, 900), source_token=1)
    assert not widget._hover_preview.popup.isVisible()
    assert widget._thumbnail_visible_signature_value() != generation
    assert [frame for _rect, frame in strip._tile_frames(strip._timeline_rect())] == [2, 20, 900]
