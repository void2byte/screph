"""The hover popup is independent of timeline navigation and selection."""

import json

import pytest
from PySide6.QtCore import QObject, QPoint, Signal, Qt
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import QScrollArea, QWidget

from screen_selector.cv.timeline.settings import TimelineModuleSettings
from screen_selector.cv.timeline.widget import CVAdvancedTimelineWidget
from screen_selector.selector.ui.shell.dock_builder import _bind_timeline_preview_width


class Frames(QObject):
    timeline_revision_changed = Signal(object)

    def __init__(self):
        super().__init__()
        self.timeline_revision = 0
        self.images = []
        self.requests = []
        for color in ("red", "green", "blue"):
            image = QImage(960, 540, QImage.Format.Format_RGB32)
            image.fill(QColor(color))
            self.images.append(image)

    def get_frame_count(self):
        return len(self.images)

    def get_timeline_preview_source(self, frame):
        self.requests.append(frame)
        return self.images[frame]

    def get_frame(self, frame):
        return QPixmap.fromImage(self.images[frame])


@pytest.fixture
def timeline(qtbot, monkeypatch, tmp_path):
    monkeypatch.setattr(
        "screen_selector.cv.timeline.settings.timeline_settings_path",
        lambda: tmp_path / "timeline_settings.json",
    )
    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.persistence.timeline_selection_state_path",
        lambda: tmp_path / "selection.json",
    )
    source = Frames()
    settings = TimelineModuleSettings(presentation_mode="expanded")
    (tmp_path / "timeline_settings.json").write_text(
        json.dumps(settings.to_dict()), encoding="utf-8",
    )
    widget = CVAdvancedTimelineWidget(
        frame_source=source, settings=settings,
    )
    qtbot.addWidget(widget)
    widget.resize(760, 220)
    widget.move(50, 500)
    widget.set_frame_count(3)
    widget.set_current_frame(0)
    widget.show()
    qtbot.waitExposed(widget)
    qtbot.mouseMove(widget.header_bar, QPoint(2, 2))
    yield widget, source
    widget.cleanup()


def _hover(qtbot, widget, frame):
    strip = widget.timeline_canvas
    point = strip.frame_marker_rect(frame).center().toPoint()
    qtbot.mouseMove(strip, point)
    return point


def test_hover_preview_uses_live_info_width_without_navigating(timeline, qtbot, tmp_path):
    widget, source = timeline
    info = QScrollArea()
    qtbot.addWidget(info)
    info.resize(430, 300)
    info.setWidget(QWidget())
    info.show()
    qtbot.waitExposed(info)
    _bind_timeline_preview_width(widget, info)
    requested = []
    widget.go_to_frame_requested.connect(requested.append)
    selection = widget.get_interval_selection_snapshot()
    preview = widget._hover_preview
    _hover(qtbot, widget, 1)
    qtbot.waitUntil(lambda: preview._image is not None)
    assert preview.popup.isVisible()
    assert preview._image.pixelColor(0, 0) == QColor("green")
    assert abs(preview.popup.width() - info.viewport().width()) <= 2
    assert preview.popup.caption.text() == "Кадр 2"
    assert preview.popup.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
    assert preview.popup.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    assert widget._state.current_frame == 0 and requested == []
    assert widget.get_interval_selection_snapshot() == selection
    assert preview.popup.grab().save(str(tmp_path / "timeline-hover-preview.png"))

    info.resize(560, 300)
    _hover(qtbot, widget, 2)
    qtbot.waitUntil(lambda: preview._image is not None and
                    preview._image.pixelColor(0, 0) == QColor("blue"))
    assert abs(preview.popup.width() - info.viewport().width()) <= 2
    assert widget._state.current_frame == 0 and requested == []
    qtbot.mouseMove(widget.header_bar, QPoint(2, 2))
    qtbot.waitUntil(lambda: not preview.popup.isVisible())


def test_hover_debounces_cancels_and_clears_on_source_change(timeline, qtbot):
    widget, source = timeline
    preview = widget._hover_preview
    for frame in (0, 1, 2, 0, 1, 2):
        _hover(qtbot, widget, frame)
    qtbot.waitUntil(lambda: preview._image is not None)
    assert source.requests == [2]
    assert preview.popup.caption.text() == "Кадр 3"
    assert preview._image.pixelColor(0, 0) == QColor("blue")
    source.timeline_revision += 1
    source.timeline_revision_changed.emit({})
    assert not preview.popup.isVisible()
    assert preview._frame is None
    _hover(qtbot, widget, 0)
    qtbot.mouseMove(widget.header_bar, QPoint(2, 2))
    qtbot.wait(130)
    assert not preview.popup.isVisible()
    assert source.requests == [2]


def test_hover_reprojects_pointer_after_viewport_change_and_closes(timeline, qtbot):
    widget, source = timeline
    preview = widget._hover_preview
    _hover(qtbot, widget, 1)
    qtbot.waitUntil(lambda: preview._image is not None)
    widget.set_frame_count(0)
    qtbot.waitUntil(lambda: not preview.popup.isVisible())
    widget.set_frame_count(3)
    _hover(qtbot, widget, 2)
    widget.cleanup()
    qtbot.wait(130)
    assert not preview.popup.isVisible()
    assert preview._closed and preview.source._closed


def test_stationary_hover_tracks_panned_range_without_seeking(timeline, qtbot):
    widget, source = timeline
    source.images *= 40
    widget.set_frame_count(len(source.images))
    widget.navigation.set_viewport(0, 19, zoom=6)
    preview = widget._hover_preview
    _hover(qtbot, widget, 8)
    qtbot.waitUntil(lambda: preview._image is not None)
    assert preview._frame == 8
    widget.navigation.set_viewport(30, 49, zoom=6)
    qtbot.waitUntil(lambda: preview._frame == 38 and preview._image is not None)
    assert preview._image.pixelColor(0, 0) == QColor("blue")
    assert widget._state.current_frame == 0
    assert preview.popup.screen().availableGeometry().contains(preview.popup.geometry())


@pytest.mark.parametrize("canvas_enabled,popup_enabled", [(False, False), (False, True),
                                                         (True, False), (True, True)])
def test_hover_menu_controls_canvas_and_popup_independently(timeline, qtbot,
                                                           canvas_enabled, popup_enabled):
    widget, source = timeline
    toolbar = widget.header_bar.presentation_toolbar
    for action, enabled in ((toolbar.live_hover_preview_action, canvas_enabled),
                            (toolbar.hover_popup_preview_action, popup_enabled)):
        if action.isChecked() != enabled:
            action.trigger()
    selection = widget.get_interval_selection_snapshot()
    requested = []
    widget.go_to_frame_requested.connect(requested.append)
    _hover(qtbot, widget, 1)
    if popup_enabled:
        qtbot.waitUntil(lambda: widget._hover_preview._image is not None)
        assert widget._hover_preview.popup.isVisible()
    else:
        qtbot.wait(140)
        assert source.requests == []
        assert not widget._hover_preview.popup.isVisible()
    assert requested == ([1] if canvas_enabled else [])
    assert widget._state.current_frame == (1 if canvas_enabled else 0)
    assert widget.get_interval_selection_snapshot() == selection


def test_disabling_hover_popup_hides_window_and_cancels_pending_request(timeline, qtbot):
    widget, source = timeline
    preview = widget._hover_preview
    action = widget.header_bar.presentation_toolbar.hover_popup_preview_action
    _hover(qtbot, widget, 1)
    qtbot.waitUntil(lambda: preview._image is not None)
    action.trigger()
    assert not preview.popup.isVisible()
    assert preview.source._current is None
    action.trigger()
    _hover(qtbot, widget, 2)
    action.trigger()
    qtbot.wait(140)
    assert source.requests == [1]
    assert not preview.popup.isVisible()


def test_settings_snapshot_disables_hover_popup_immediately(timeline, qtbot):
    widget, _source = timeline
    _hover(qtbot, widget, 1)
    qtbot.waitUntil(lambda: widget._hover_preview.popup.isVisible())
    widget.apply_settings_snapshot(TimelineModuleSettings(
        presentation_mode="expanded", hover_popup_preview=False, live_hover_preview=True,
    ))
    assert not widget._hover_preview.popup.isVisible()
    toolbar = widget.header_bar.presentation_toolbar
    assert not toolbar.hover_popup_preview_action.isChecked()
    assert toolbar.live_hover_preview_action.isChecked()
