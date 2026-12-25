"""Readable plot labels and one geometry for painted and activated markers."""
from dataclasses import replace

import pytest
from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication, QToolTip

from screen_selector.cv.sequences.contracts import (
    SequenceBooleanLane, SequenceBooleanPoint, SequencePlotPoint, SequencePlotSeries,
)
from screen_selector.cv.sequences.ui.plot_view import SequencePlotView


@pytest.fixture
def plot(qtbot):
    widget = SequencePlotView()
    qtbot.addWidget(widget)
    series = SequencePlotSeries("score", "Boundary score", "ratio",
        tuple(SequencePlotPoint(i, i, .8 if i in (4, 9) else .01) for i in range(13)))
    lane = SequenceBooleanLane("boundary", "Boundary",
        tuple(SequenceBooleanPoint(i, i, None if i == 2 else i in (4, 9)) for i in range(13)))
    widget.set_series((series,), boolean_lanes=(lane,))
    widget.resize(640, widget.minimumHeight())
    widget.show()
    qtbot.waitExposed(widget)
    return widget


def assert_label_space(widget):
    geometry = widget._geometry()
    bounds = QRectF(widget.rect())
    previous = None
    for band in geometry.bands:
        assert bounds.contains(band.title) and bounds.contains(band.data)
        assert band.title.bottom() < band.data.top() - widget._MARKER_RADIUS
        if previous is not None:
            assert previous.bottom() + widget._MARKER_RADIUS < band.title.top()
        for index, (label, _text) in enumerate(band.labels):
            assert bounds.contains(label)
            assert label.right() < band.data.left() - widget._MARKER_RADIUS
            if index:
                assert band.labels[index - 1][0].bottom() < label.top()
            # Label hit regions must not navigate to the first frame.
            assert widget._frame_at_position(label.center()) is None
        previous = band.data
    assert bounds.contains(geometry.axis)
    assert previous.bottom() + widget._MARKER_RADIUS < geometry.axis.top()


@pytest.mark.parametrize("font_size", [9, 18])
@pytest.mark.parametrize("width", [180, 960])
def test_long_caption_and_units_stay_separate_from_markers(qtbot, plot, font_size, width):
    label = "Величина различия соседних кадров — подробное имя измерения " * 3
    series = replace(plot.series[0], label=label, unit="нормированное отношение")
    plot.setFont(QFont(plot.font().family(), font_size))
    plot.set_series((series,), boolean_lanes=plot.boolean_lanes)
    plot.resize(width, plot.minimumHeight())
    assert plot.width() == width and plot.minimumWidth() == 0
    assert_label_space(plot)
    band = plot._geometry().bands[0]
    visible = plot.fontMetrics().elidedText(band.caption, Qt.TextElideMode.ElideMiddle, int(band.title.width()))
    assert "…" in visible
    assert plot.fontMetrics().horizontalAdvance(visible) <= band.title.width() + 1
    assert band.caption in plot.accessibleDescription()
    qtbot.mouseMove(plot, band.title.center().toPoint())
    assert QToolTip.text() == band.caption
    assert plot._hover_frame is None
    assert not plot.grab().isNull()


@pytest.mark.parametrize("band,frame", [(0, 0), (0, 4), (0, 9), (0, 12),
                                         (1, 0), (1, 2), (1, 4), (1, 9), (1, 12)])
def test_current_point_query_matches_numeric_boolean_missing_and_endpoints(qtbot, plot, band, frame):
    position = plot.point_for_frame(frame, band=band).toPoint()
    with qtbot.waitSignal(plot.frame_activated) as activated:
        qtbot.mouseClick(plot, Qt.MouseButton.LeftButton, pos=position)
    assert activated.args == [frame]
    qtbot.mouseMove(plot, position)
    assert plot._hover_frame == frame and plot._hover_band == band
    assert plot._frame_at_position(QPointF(position)) == frame
    if band:
        expected = "нет данных" if frame == 2 else "да" if frame in (4, 9) else "нет"
        assert QToolTip.text().endswith(": " + expected)


def test_resize_font_and_language_change_recompute_geometry(qtbot, plot, monkeypatch):
    original = plot.point_for_frame(9, band=1)
    plot.resize(300, plot.height() + 60)
    assert plot.point_for_frame(9, band=1) != original
    previous_minimum = plot.minimumHeight()
    font = QFont(plot.font())
    font.setPointSize(22)
    plot.setFont(font)
    assert plot.minimumHeight() > previous_minimum
    assert_label_space(plot)
    # Simulate a translated label through the widget's actual retranslation event.
    old_tr = plot.tr
    missing_label = "No persisted observation is available for this frame"
    monkeypatch.setattr(plot, "tr", lambda text: missing_label if text == "нет данных" else old_tr(text))
    before = plot.point_for_frame(0, band=1)
    QApplication.sendEvent(plot, QEvent(QEvent.Type.LanguageChange))
    labels = plot._geometry().bands[1].labels
    assert labels[1][1] == missing_label
    assert plot.point_for_frame(0, band=1).x() >= before.x()
    assert_label_space(plot)
    qtbot.mouseMove(plot, labels[1][0].center().toPoint())
    assert QToolTip.text() == missing_label


def test_small_viewport_keeps_labels_bounded_and_sparse_true_clickable(qtbot, plot):
    series = replace(plot.series[0], points=(SequencePlotPoint(0, 0, 0), SequencePlotPoint(999, 999, 1)))
    lane = replace(plot.boolean_lanes[0], points=tuple(
        SequenceBooleanPoint(frame, frame, frame == 317) for frame in range(1000)))
    plot.set_series((series,), boolean_lanes=(lane,))
    plot.resize(160, 1)
    assert plot.width() == 160 and plot.minimumWidth() == 0
    assert plot.height() == plot.minimumHeight()
    assert_label_space(plot)
    position = plot.point_for_frame(317, band=1).toPoint()
    with qtbot.waitSignal(plot.frame_activated) as activated:
        qtbot.mouseClick(plot, Qt.MouseButton.LeftButton, pos=position)
    assert activated.args == [317]
    with qtbot.waitSignal(plot.frame_activated) as activated:
        qtbot.keyClick(plot, Qt.Key.Key_Right)
    assert activated.args == [318]
    assert not plot.grab().isNull()


def test_point_query_rejects_absent_frame_and_cleared_data(plot):
    with pytest.raises(LookupError, match="not present"):
        plot.point_for_frame(20)
    copied = plot.point_for_frame(9)
    plot.set_series(())
    with pytest.raises(LookupError, match="unavailable"):
        plot.point_for_frame(9)
    assert copied != QPointF()


def test_single_constant_numeric_series_stays_clickable(qtbot, plot):
    series = replace(plot.series[0], points=(SequencePlotPoint(9, 0, .8),))
    plot.set_series((series,))
    assert_label_space(plot)
    with qtbot.waitSignal(plot.frame_activated) as activated:
        qtbot.mouseClick(plot, Qt.MouseButton.LeftButton, pos=plot.point_for_frame(9).toPoint())
    assert activated.args == [9]
