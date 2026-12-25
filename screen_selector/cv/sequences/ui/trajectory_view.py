"""Small dependency-free 2D trajectory view for typed Sequence outputs."""

from __future__ import annotations

from collections import defaultdict

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QPainter, QPen
from PySide6.QtWidgets import QToolTip, QWidget

from ..contracts import SequenceTrajectoryPoint


class SequenceTrajectoryView(QWidget):
    """Render a bounded 2D trajectory without assuming world coordinates."""

    frame_activated = Signal(int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._points: tuple[SequenceTrajectoryPoint, ...] = ()
        self._gap_frames: tuple[int, ...] = ()
        self._hover_index: int | None = None
        self.setMinimumHeight(220)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(
            self.tr("Типизированная двумерная траектория последовательности")
        )
        self.setMouseTracking(True)

    @property
    def points(self) -> tuple[SequenceTrajectoryPoint, ...]:
        return self._points

    @property
    def gap_frames(self) -> tuple[int, ...]:
        return self._gap_frames

    def set_trajectory(
        self,
        points: tuple[SequenceTrajectoryPoint, ...],
        *,
        gap_frames: tuple[int, ...] = (),
    ) -> None:
        normalized = tuple(points)
        if any(not isinstance(item, SequenceTrajectoryPoint) for item in normalized):
            raise TypeError("Trajectory points must be SequenceTrajectoryPoint values.")
        self._points = normalized
        self._gap_frames = tuple(dict.fromkeys(int(item) for item in gap_frames))
        self._hover_index = None
        self.update()

    def mousePressEvent(self, event) -> None:
        point = self._nearest_screen_point(event.position())
        if point is not None:
            self.frame_activated.emit(point.timeline_frame_index)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        point = self._nearest_screen_point(pos)
        if point is not None:
            new_index = next(
                (i for i, p in enumerate(self._points) if p is point),
                None,
            )
            if new_index != self._hover_index:
                self._hover_index = new_index
                self.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
                tooltip = self.tr("Кадр {frame}\nx={x:.4g}, y={y:.4g}").format(
                    frame=point.timeline_frame_index,
                    x=point.x,
                    y=point.y,
                )
                QToolTip.showText(
                    self.mapToGlobal(pos.toPoint()),
                    tooltip,
                    self,
                )
                self.update()
        else:
            if self._hover_index is not None:
                self._hover_index = None
                self.setCursor(QCursor(Qt.CursorShape.ArrowCursor))
                QToolTip.hideText()
                self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        if self._hover_index is not None:
            self._hover_index = None
            self.setCursor(QCursor(Qt.CursorShape.ArrowCursor))
            QToolTip.hideText()
            self.update()
        super().leaveEvent(event)

    def keyPressEvent(self, event) -> None:
        if (
            event.key()
            not in {
                Qt.Key.Key_Left,
                Qt.Key.Key_Right,
            }
            or not self._points
        ):
            super().keyPressEvent(event)
            return
        selected_index = next(
            (index for index, point in enumerate(self._points) if point.selected),
            0,
        )
        step = -1 if event.key() == Qt.Key.Key_Left else 1
        target_index = min(
            len(self._points) - 1,
            max(0, selected_index + step),
        )
        self.frame_activated.emit(self._points[target_index].timeline_frame_index)
        event.accept()

    def paintEvent(self, event) -> None:
        del event
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.fillRect(self.rect(), self.palette().base())
            if not self._points:
                painter.setPen(self.palette().text().color())
                painter.drawText(
                    self.rect(),
                    Qt.AlignmentFlag.AlignCenter,
                    self.tr("Нет данных траектории"),
                )
                return

            plot_rect = QRectF(
                42.0,
                14.0,
                max(1.0, float(self.width()) - 56.0),
                max(1.0, float(self.height()) - 48.0),
            )
            mapped = self._mapped_points(plot_rect)
            painter.setPen(QPen(QColor("#808080"), 1.0))
            painter.drawRect(plot_rect)

            segments: dict[int, list[tuple[SequenceTrajectoryPoint, QPointF]]] = (
                defaultdict(list)
            )
            for point, screen_point in mapped:
                segments[point.segment_index].append((point, screen_point))

            hover_point = (
                self._points[self._hover_index]
                if self._hover_index is not None and self._hover_index < len(self._points)
                else None
            )

            for segment_index, segment in segments.items():
                # Highlight active segment
                is_active_segment = (
                    hover_point is not None and hover_point.segment_index == segment_index
                )
                line_color = QColor("#1565c0") if is_active_segment else QColor("#2979ff")
                line_width = 2.5 if is_active_segment else 2.0
                painter.setPen(QPen(line_color, line_width))
                for previous, current in zip(segment, segment[1:]):
                    painter.drawLine(previous[1], current[1])

                for point, screen_point in segment:
                    selected = point.selected
                    is_hover = point is hover_point
                    if is_hover:
                        painter.setPen(QPen(QColor("#ff6f00"), 2.5))
                        radius = 7.0
                    elif selected:
                        painter.setPen(QPen(QColor("#d1495b"), 2.0))
                        radius = 5.0
                    else:
                        painter.setPen(QPen(line_color, 2.0))
                        radius = 2.5
                    painter.drawEllipse(screen_point, radius, radius)

            painter.setPen(self.palette().text().color())
            first = self._points[0].timeline_frame_index
            last = self._points[-1].timeline_frame_index
            suffix = (
                self.tr(" · разрывы: {count}").format(count=len(self._gap_frames))
                if self._gap_frames
                else ""
            )
            painter.drawText(
                QRectF(
                    plot_rect.left(),
                    plot_rect.bottom() + 6.0,
                    plot_rect.width(),
                    24.0,
                ),
                Qt.AlignmentFlag.AlignCenter,
                self.tr("Кадры таймлайна {first}–{last}{suffix}").format(
                    first=first,
                    last=last,
                    suffix=suffix,
                ),
            )

    def _mapped_points(
        self,
        plot_rect: QRectF,
    ) -> tuple[tuple[SequenceTrajectoryPoint, QPointF], ...]:
        minimum_x = min(item.x for item in self._points)
        maximum_x = max(item.x for item in self._points)
        minimum_y = min(item.y for item in self._points)
        maximum_y = max(item.y for item in self._points)
        x_span = max(1e-9, maximum_x - minimum_x)
        y_span = max(1e-9, maximum_y - minimum_y)
        scale = min(
            plot_rect.width() / x_span,
            plot_rect.height() / y_span,
        )
        content_width = x_span * scale
        content_height = y_span * scale
        offset_x = plot_rect.left() + (plot_rect.width() - content_width) / 2.0
        offset_y = plot_rect.top() + (plot_rect.height() - content_height) / 2.0
        return tuple(
            (
                item,
                QPointF(
                    offset_x + (item.x - minimum_x) * scale,
                    offset_y + (maximum_y - item.y) * scale,
                ),
            )
            for item in self._points
        )

    def _nearest_screen_point(
        self,
        position,
    ) -> SequenceTrajectoryPoint | None:
        if not self._points:
            return None
        plot_rect = QRectF(
            42.0,
            14.0,
            max(1.0, float(self.width()) - 56.0),
            max(1.0, float(self.height()) - 48.0),
        )
        best_point, best_dist = None, float("inf")
        for point, screen in self._mapped_points(plot_rect):
            dist = (screen.x() - position.x()) ** 2 + (screen.y() - position.y()) ** 2
            if dist < best_dist:
                best_dist = dist
                best_point = point
        # Only snap if within 20px
        if best_dist > 400.0:
            return None
        return best_point


__all__ = ["SequenceTrajectoryView"]
