"""Small dependency-free plot view for typed bounded Sequence series."""

from __future__ import annotations

from dataclasses import dataclass
from math import ceil

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QFontMetricsF, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QToolTip, QWidget

from ..contracts import SequenceBooleanLane, SequencePlotSeries


@dataclass(frozen=True)
class _PlotBand:
    title: QRectF
    caption: str
    data: QRectF
    labels: tuple[tuple[QRectF, str], ...]
    points: tuple[QPointF, ...]


@dataclass(frozen=True)
class _PlotGeometry:
    bands: tuple[_PlotBand, ...]
    axis: QRectF
    axis_caption: str


class SequencePlotView(QWidget):
    """Render each unit-bearing series on its own scale band."""

    frame_activated = Signal(int)
    _COLORS = tuple(QColor(value) for value in (
        "#2979ff", "#d1495b", "#2a9d8f", "#8f5bd7", "#e67e22", "#607d8b"))
    _MARKER_RADIUS = 5.0

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._series: tuple[SequencePlotSeries, ...] = ()
        self._boolean_lanes: tuple[SequenceBooleanLane, ...] = ()
        self._hover_frame: int | None = None
        self._hover_band: int | None = None
        self._hover_text = ""
        self._navigation_frame: int | None = None
        self.retranslate_ui()
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)

    @property
    def series(self) -> tuple[SequencePlotSeries, ...]:
        return self._series

    @property
    def boolean_lanes(self) -> tuple[SequenceBooleanLane, ...]:
        return self._boolean_lanes

    def _items(self):
        return (*self._series, *self._boolean_lanes)

    @staticmethod
    def _caption(item):
        unit = getattr(item, "unit", "")
        return item.label + (f" [{unit}]" if unit else "")

    def _boolean_labels(self):
        return self.tr("да"), self.tr("нет данных"), self.tr("нет")

    def _metrics(self):
        metrics = QFontMetricsF(self.font())
        line = ceil(metrics.height())
        gap = max(ceil(self._MARKER_RADIUS + 2), ceil(line / 3))
        padding = max(ceil(self._MARKER_RADIUS + 2), ceil(line / 2))
        return metrics, line, gap, padding

    def _band_heights(self, line, gap):
        return tuple(3 * line + 2 * gap if isinstance(item, SequenceBooleanLane)
                     else max(3 * line, 2 * self._MARKER_RADIUS + line)
                     for item in self._items())

    def _update_minimum_height(self):
        _metrics, line, gap, padding = self._metrics()
        heights = self._band_heights(line, gap)
        self.setMinimumHeight(ceil(2 * padding + line + sum(
            line + height + 3 * gap for height in heights)))
        self.updateGeometry()

    def retranslate_ui(self) -> None:
        self.setAccessibleName(self.tr("Типизированный график результата последовательности"))
        description = self.tr(
            "Числовые значения и логические результаты показаны отдельно. "
            "Логические маркеры: ромб — да, круг — нет, крест — нет данных. "
            "Нажмите маркер для перехода к точному кадру; стрелки перемещают выбор.")
        if self._items():
            description += "\n" + self.tr("Ряды: {labels}").format(
                labels="; ".join(self._caption(item) for item in self._items()))
        self.setAccessibleDescription(description)
        self._update_minimum_height()
        self._clear_hover()
        self.update()

    def changeEvent(self, event) -> None:
        if hasattr(self, "_series"):
            if event.type() == QEvent.Type.LanguageChange:
                self.retranslate_ui()
            elif event.type() in (QEvent.Type.FontChange, QEvent.Type.ApplicationFontChange,
                                  QEvent.Type.StyleChange):
                self._update_minimum_height()
                self._clear_hover()
        super().changeEvent(event)

    def resizeEvent(self, event) -> None:
        self._clear_hover()
        super().resizeEvent(event)

    def set_series(self, series: tuple[SequencePlotSeries, ...], *,
                   boolean_lanes: tuple[SequenceBooleanLane, ...] = ()) -> None:
        normalized, lanes = tuple(series), tuple(boolean_lanes)
        if any(not isinstance(item, SequencePlotSeries) for item in normalized):
            raise TypeError("Plot series must be SequencePlotSeries values.")
        if any(not isinstance(item, SequenceBooleanLane) for item in lanes):
            raise TypeError("Boolean lanes must be SequenceBooleanLane values.")
        self._series, self._boolean_lanes = normalized, lanes
        self._navigation_frame = None
        self.retranslate_ui()

    def _geometry(self) -> _PlotGeometry:
        """One uncached layout for painting, tooltips and exact hit queries."""
        metrics, line, gap, padding = self._metrics()
        items = self._items()
        all_points = tuple(point for item in items for point in item.points)
        if not all_points:
            return _PlotGeometry((), QRectF(), "")
        minimum = min(point.timeline_frame_index for point in all_points)
        maximum = max(point.timeline_frame_index for point in all_points)
        span = max(1, maximum - minimum)
        available_width = max(0., self.width() - 2 * padding)
        texts = self._boolean_labels()
        gutter = (min(max(metrics.horizontalAdvance(text) for text in texts),
                      available_width * .32) if self._boolean_lanes else 0.)
        left = padding + gutter + (gap if gutter else 0) + self._MARKER_RADIUS
        width = max(0., self.width() - padding - self._MARKER_RADIUS - left)
        heights = self._band_heights(line, gap)
        extra = max(0., self.height() - self.minimumHeight()) / len(items)
        bands, top = [], float(padding)
        for item, height in zip(items, heights):
            title = QRectF(padding, top, available_width, line)
            data = QRectF(left, title.bottom() + gap, width, height + extra)
            labels = ()
            if isinstance(item, SequenceBooleanLane):
                row_height = data.height() / 3
                centers = tuple(data.top() + (row + .5) * row_height for row in range(3))
                labels = tuple((QRectF(padding, y - line / 2, gutter, line), text)
                               for y, text in zip(centers, texts))
                positions = {True: centers[0], None: centers[1], False: centers[2]}
                ys = tuple(positions[point.value] for point in item.points)
            else:
                values = tuple(point.value for point in item.points)
                low, high = min(values, default=0.), max(values, default=0.)
                if high == low:
                    low, high = low - .5, high + .5
                ys = tuple(data.bottom() - (point.value - low) / (high - low) * data.height()
                           for point in item.points)
            points = tuple(QPointF(left + (point.timeline_frame_index - minimum) / span * width, y)
                           for point, y in zip(item.points, ys))
            bands.append(_PlotBand(title, self._caption(item), data, labels, points))
            top = data.bottom() + 2 * gap
        axis = QRectF(padding, top, available_width, line)
        caption = self.tr("Кадры таймлайна {minimum_frame}–{maximum_frame}").format(
            minimum_frame=minimum, maximum_frame=maximum)
        return _PlotGeometry(tuple(bands), axis, caption)

    def point_for_frame(self, frame: int, *, band: int = 0) -> QPointF:
        """Return a current widget-local marker position; callers may copy it before a click."""
        items, geometry = self._items(), self._geometry()
        if not 0 <= band < len(geometry.bands):
            raise LookupError("Plot band is unavailable.")
        if geometry.bands[band].data.width() <= 0:
            raise LookupError("Plot has no horizontal space for markers.")
        for point, position in zip(items[band].points, geometry.bands[band].points):
            if point.timeline_frame_index == frame:
                return QPointF(position)
        raise LookupError(f"Frame {frame} is not present in plot band {band}.")

    def _hit(self, position, geometry):
        for index, (item, band) in enumerate(zip(self._items(), geometry.bands)):
            radius = self._MARKER_RADIUS
            if (band.data.width() <= 0 or not band.points
                    or not band.data.adjusted(-radius, -radius, radius, radius).contains(position)):
                continue
            if isinstance(item, SequenceBooleanLane):
                nearest = min(range(len(band.points)), key=lambda i:
                              (band.points[i].x() - position.x()) ** 2
                              + (band.points[i].y() - position.y()) ** 2)
            else:
                nearest = min(range(len(band.points)), key=lambda i: abs(band.points[i].x() - position.x()))
            return index, item.points[nearest].timeline_frame_index
        return None, None

    def _frame_at_position(self, position: QPointF) -> int | None:
        return self._hit(position, self._geometry())[1]

    def _value_at_frame(self, frame: int, band: int | None = None):
        items = self._items()
        for item in (items if band is None else (items[band],)):
            for point in item.points:
                if point.timeline_frame_index == frame:
                    return point.value, self._caption(item)
        return None, ""

    def _label_at_position(self, position, geometry):
        for band in geometry.bands:
            for rectangle, text in ((band.title, band.caption), *band.labels):
                if rectangle.contains(position):
                    return text
        return geometry.axis_caption if geometry.axis.contains(position) else ""

    def mousePressEvent(self, event) -> None:
        frame = self._frame_at_position(event.position())
        if frame is not None:
            self._navigation_frame = frame
            self.frame_activated.emit(frame)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        position, geometry = event.position(), self._geometry()
        band, frame = self._hit(position, geometry)
        tooltip = self._label_at_position(position, geometry)
        if frame is not None:
            value, label = self._value_at_frame(frame, band)
            formatted = (self.tr("да") if value is True else self.tr("нет") if value is False
                         else self.tr("нет данных") if value is None else f"{value:.6g}")
            tooltip = self.tr("Кадр {frame}").format(frame=frame) + f"\n{label}: {formatted}"
        if (frame, band, tooltip) != (self._hover_frame, self._hover_band, self._hover_text):
            self._hover_frame, self._hover_band, self._hover_text = frame, band, tooltip
            self.setCursor(QCursor(Qt.CursorShape.PointingHandCursor if frame is not None else Qt.CursorShape.ArrowCursor))
            if tooltip:
                QToolTip.showText(self.mapToGlobal(position.toPoint()), tooltip, self)
            else:
                QToolTip.hideText()
            self.update()
        super().mouseMoveEvent(event)

    def _clear_hover(self):
        self._hover_frame = self._hover_band = None
        self._hover_text = ""
        self.setCursor(QCursor(Qt.CursorShape.ArrowCursor))
        QToolTip.hideText()

    def leaveEvent(self, event) -> None:
        self._clear_hover()
        self.update()
        super().leaveEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() in {Qt.Key.Key_Left, Qt.Key.Key_Right}:
            points = tuple(point for item in self._items() for point in item.points)
            frames = sorted({point.timeline_frame_index for point in points})
            if frames:
                current = self._navigation_frame if self._navigation_frame is not None else self._hover_frame
                if current is None:
                    current = next((point.timeline_frame_index for point in points if point.selected), frames[0])
                index = frames.index(current)
                step = -1 if event.key() == Qt.Key.Key_Left else 1
                self._hover_frame = frames[max(0, min(len(frames) - 1, index + step))]
                self._navigation_frame = self._hover_frame
                self.frame_activated.emit(self._hover_frame)
                self.update()
            event.accept()
            return
        super().keyPressEvent(event)

    def _draw_label(self, painter, rectangle, text, *, elide=Qt.TextElideMode.ElideMiddle):
        # Middle elision keeps both the identifying beginning and unit suffix.
        visible = self.fontMetrics().elidedText(text, elide,
                                                max(0, int(rectangle.width())))
        painter.setPen(self.palette().text().color())
        painter.drawText(rectangle, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, visible)

    def paintEvent(self, event) -> None:
        del event
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.fillRect(self.rect(), self.palette().base())
            geometry = self._geometry()
            if not geometry.bands:
                painter.setPen(self.palette().text().color())
                painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.tr("Нет данных для графика"))
                return
            hover_x = next((position.x() for item, band in zip(self._items(), geometry.bands)
                            for point, position in zip(item.points, band.points)
                            if point.timeline_frame_index == self._hover_frame), None)
            for index, (item, band) in enumerate(zip(self._items(), geometry.bands)):
                self._draw_label(painter, band.title, band.caption)
                for rectangle, text in band.labels:
                    self._draw_label(painter, rectangle, text, elide=Qt.TextElideMode.ElideRight)
                painter.setPen(QPen(self.palette().mid().color(), 1.0))
                painter.drawRect(band.data)
                if hover_x is not None:
                    painter.setPen(QPen(self.palette().mid().color(), 1.0, Qt.PenStyle.DashLine))
                    painter.drawLine(QPointF(hover_x, band.data.top()), QPointF(hover_x, band.data.bottom()))
                if isinstance(item, SequenceBooleanLane):
                    self._paint_boolean_lane(painter, item, band)
                else:
                    color = self._COLORS[index % len(self._COLORS)]
                    previous = None
                    for point, position in zip(item.points, band.points):
                        painter.setPen(QPen(color, 1.8))
                        if previous is not None:
                            painter.drawLine(previous, position)
                        hovered = point.timeline_frame_index == self._hover_frame
                        radius = self._MARKER_RADIUS if hovered or point.selected else 2.
                        if hovered:
                            painter.setPen(QPen(QColor("#ff6f00"), 2.5))
                        painter.drawEllipse(position, radius, radius)
                        previous = position
            self._draw_label(painter, geometry.axis, geometry.axis_caption)

    def _paint_boolean_lane(self, painter, lane, band):
        palette = self.palette()
        # Draw true last so rare positives stay visible even at colliding pixels.
        for point, center in sorted(zip(lane.points, band.points), key=lambda item: item[0].value is True):
            radius = self._MARKER_RADIUS if point.selected or point.timeline_frame_index == self._hover_frame else 3.
            color = palette.highlight().color() if point.value is True else palette.text().color()
            painter.setPen(QPen(color, 2.0 if point.selected else 1.5))
            painter.setBrush(color if point.value is True else Qt.BrushStyle.NoBrush)
            if point.value is True:
                painter.drawPolygon(QPolygonF([QPointF(center.x(), center.y() - radius),
                    QPointF(center.x() + radius, center.y()), QPointF(center.x(), center.y() + radius),
                    QPointF(center.x() - radius, center.y())]))
            elif point.value is False:
                painter.drawEllipse(center, radius, radius)
            else:
                painter.drawLine(center + QPointF(-radius, -radius), center + QPointF(radius, radius))
                painter.drawLine(center + QPointF(-radius, radius), center + QPointF(radius, -radius))
        painter.setBrush(Qt.BrushStyle.NoBrush)


__all__ = ["SequencePlotView"]
