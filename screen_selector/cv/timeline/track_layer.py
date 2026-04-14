from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPaintEvent, QPainter, QPen
from PySide6.QtWidgets import QWidget

from .tracks.models import TimelineTrackSlice


class TimelineTrackLayer(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._visible_start_frame = 0
        self._visible_end_frame = 0
        self._current_frame = 0
        self._track_slices: list[TimelineTrackSlice] = []
        self.setMinimumHeight(48)

    def sizeHint(self) -> QSize:
        height = 12 + sum(track.descriptor.height for track in self._track_slices)
        return QSize(320, max(56, height))

    def set_visible_range(self, start_frame: int, end_frame: int) -> None:
        self._visible_start_frame = max(0, int(start_frame))
        self._visible_end_frame = max(self._visible_start_frame, int(end_frame))
        self.update()

    def set_current_frame(self, frame_index: int) -> None:
        self._current_frame = max(0, int(frame_index))
        self.update()

    def set_track_slices(self, track_slices: list[TimelineTrackSlice]) -> None:
        self._track_slices = list(track_slices)
        self.updateGeometry()
        self.update()

    def _frame_to_x(self, frame_index: int, rect: QRectF) -> float:
        if self._visible_end_frame <= self._visible_start_frame:
            return rect.left()
        ratio = max(
            0.0,
            min(
                float(frame_index - self._visible_start_frame)
                / float(self._visible_end_frame - self._visible_start_frame),
                1.0,
            ),
        )
        return rect.left() + rect.width() * ratio

    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        y_offset = 6.0
        for track_slice in self._track_slices:
            row_height = float(track_slice.descriptor.height)
            row_rect = QRectF(0.0, y_offset, float(self.width()), row_height)

            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#0f172a"))
            painter.drawRoundedRect(row_rect.adjusted(0.0, 0.0, -1.0, -1.0), 6.0, 6.0)

            title_rect = QRectF(row_rect.left() + 8.0, row_rect.top() + 4.0, 120.0, 16.0)
            painter.setPen(QColor("#cbd5e1"))
            painter.drawText(title_rect, track_slice.descriptor.title)

            summary_rect = QRectF(row_rect.right() - 180.0, row_rect.top() + 4.0, 172.0, 16.0)
            painter.setPen(QColor("#94a3b8"))
            painter.drawText(summary_rect, int(Qt.AlignmentFlag.AlignRight), track_slice.summary)

            content_rect = QRectF(
                row_rect.left() + 8.0,
                row_rect.top() + 22.0,
                row_rect.width() - 16.0,
                max(10.0, row_rect.height() - 28.0),
            )
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#1e293b"))
            painter.drawRoundedRect(content_rect, 4.0, 4.0)

            for item in track_slice.items:
                start_x = self._frame_to_x(item.start_frame, content_rect)
                end_x = self._frame_to_x(item.end_frame, content_rect)
                item_rect = QRectF(
                    start_x,
                    content_rect.top(),
                    max(6.0, end_x - start_x + 6.0),
                    content_rect.height(),
                )
                painter.setBrush(QColor(item.color))
                painter.drawRoundedRect(item_rect, 4.0, 4.0)
                if item.emphasis:
                    painter.setPen(QPen(QColor("#f8fafc"), 1.2))
                    painter.drawRoundedRect(item_rect.adjusted(0.6, 0.6, -0.6, -0.6), 4.0, 4.0)
                    painter.setPen(Qt.PenStyle.NoPen)
                if item_rect.width() > 42.0:
                    painter.setPen(QColor("#eff6ff"))
                    painter.drawText(item_rect.adjusted(6.0, 0.0, -6.0, 0.0), item.label)

            if self._visible_end_frame >= self._visible_start_frame:
                current_x = self._frame_to_x(self._current_frame, content_rect)
                painter.setPen(QPen(QColor("#fbbf24"), 1.5))
                painter.drawLine(
                    QPointF(current_x, content_rect.top() - 2.0),
                    QPointF(current_x, content_rect.bottom() + 2.0),
                )

            y_offset += row_height + 6.0
