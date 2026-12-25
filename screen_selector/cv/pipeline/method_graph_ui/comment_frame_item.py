from __future__ import annotations

import logging
from typing import Optional

from PySide6.QtCore import QCoreApplication, QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPen
from PySide6.QtWidgets import QGraphicsItem, QGraphicsObject

from .comment_frames import CommentFrameSpec
from .lock_state import is_comment_frame_locked
from .text_formatting import plain_tooltip_html


logger = logging.getLogger(__name__)


class _CommentFrameItem(QGraphicsObject):
    header_h = 30.0
    min_width = 220.0
    min_height = 140.0
    resize_handle_size = 16.0

    def __init__(self, frame: CommentFrameSpec, on_moved, view_owner=None, parent: Optional[QGraphicsItem] = None):
        super().__init__(parent)
        self.frame = frame
        self._on_moved = on_moved
        self._view_owner = view_owner
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges, True)
        self.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)
        self.setZValue(-20.0)
        self._apply_interaction_state()

    def is_locked(self) -> bool:
        return is_comment_frame_locked(self.frame)

    def _apply_interaction_state(self) -> None:
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, not self.is_locked())
        self.setToolTip(
            plain_tooltip_html(
                QCoreApplication.translate('CVMethodGraphView', "Эта группа/комментарий заблокирована.\n\nПока она не разблокирована, перемещение, изменение размера, редактирование и удаление недоступны.")
            )
            if self.is_locked()
            else ""
        )

    @property
    def width(self) -> float:
        return max(float(self.frame.size[0]), self.min_width)

    @property
    def height(self) -> float:
        return max(float(self.frame.size[1]), self.min_height)

    def boundingRect(self) -> QRectF:
        return QRectF(0.0, 0.0, self.width, self.height)

    def resize_handle_rect(self) -> QRectF:
        return QRectF(
            max(self.width - self.resize_handle_size - 8.0, 8.0),
            max(self.height - self.resize_handle_size - 8.0, 8.0),
            self.resize_handle_size,
            self.resize_handle_size,
        )

    def hit_test_resize_handle(self, local_pos: QPointF) -> bool:
        return self.resize_handle_rect().contains(local_pos)

    def set_size(self, width: float, height: float) -> None:
        normalized_width = max(float(width), self.min_width)
        normalized_height = max(float(height), self.min_height)
        current_width = float(self.frame.size[0])
        current_height = float(self.frame.size[1])
        if normalized_width == current_width and normalized_height == current_height:
            return
        self.prepareGeometryChange()
        self.frame.size = (normalized_width, normalized_height)
        self.update()

    def itemChange(self, change, value):
        if (
            change == QGraphicsItem.GraphicsItemChange.ItemPositionChange
            and self.scene() is not None
            and isinstance(value, QPointF)
            and not bool(getattr(self._view_owner, "_settling_nodes", False))
            and not bool(getattr(self._view_owner, "_updating_scene", False))
        ):
            scene_rect = self.scene().sceneRect()
            if scene_rect.isValid():
                bounds = self.boundingRect()
                min_x = scene_rect.left() + 8.0
                min_y = scene_rect.top() + 8.0
                max_x = max(min_x, scene_rect.right() - bounds.width() - 8.0)
                max_y = max(min_y, scene_rect.bottom() - bounds.height() - 8.0)
                clamped_x = min(max(float(value.x()), min_x), max_x)
                clamped_y = min(max(float(value.y()), min_y), max_y)
                if bool(getattr(self._view_owner, "_snap_to_grid", False)):
                    grid = max(int(getattr(self._view_owner, "_grid_size", 20) or 20), 8)
                    clamped_x = round(clamped_x / grid) * grid
                    clamped_y = round(clamped_y / grid) * grid
                    clamped_x = min(max(float(clamped_x), min_x), max_x)
                    clamped_y = min(max(float(clamped_y), min_y), max_y)
                return QPointF(clamped_x, clamped_y)
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            try:
                self._on_moved(self.frame.id, value)
            except Exception as exc:
                logger.debug(
                    "method_graph_view: failed to propagate comment frame move frame_id=%s",
                    str(getattr(self.frame, "id", "") or ""),
                    exc_info=exc,
                )
        try:
            return super().itemChange(change, value)
        except RuntimeError:
            logger.debug("method_graph_view: comment frame itemChange ignored after C++ deletion")
            return value

    def paint(self, painter: QPainter, option, widget=None):
        del option, widget
        rect = self.boundingRect()
        color = QColor(str(self.frame.color or "#4f6fd7"))
        if not color.isValid():
            color = QColor("#4f6fd7")
        header_color = QColor(color)
        header_color.setAlpha(78)
        body_color = QColor(color)
        body_color.setAlpha(28)
        border_color = QColor(color)
        border_color.setAlpha(170 if not self.isSelected() else 255)
        if self.isSelected():
            border_color = QColor(255, 213, 102)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(body_color))
        painter.drawRoundedRect(rect, 12, 12)
        painter.setBrush(QBrush(header_color))
        painter.drawRoundedRect(QRectF(0.0, 0.0, rect.width(), self.header_h), 12, 12)
        painter.fillRect(QRectF(0.0, self.header_h - 12.0, rect.width(), 12.0), header_color)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(border_color, 1.5, Qt.PenStyle.DashLine))
        painter.drawRoundedRect(rect, 12, 12)

        title_font = painter.font()
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(QColor(238, 243, 250))
        painter.drawText(
            QRectF(12.0, 4.0, rect.width() - 24.0, 22.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            str(self.frame.title or QCoreApplication.translate('CVMethodGraphView', "Группа")),
        )

        if self.is_locked():
            locked_rect = QRectF(max(rect.width() - 72.0, 12.0), 6.0, 60.0, 18.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(QColor(12, 18, 24, 190)))
            painter.drawRoundedRect(locked_rect, 9, 9)
            painter.setPen(QColor(238, 243, 250))
            locked_font = painter.font()
            locked_font.setBold(True)
            locked_font.setPointSize(max(locked_font.pointSize() - 1, 8))
            painter.setFont(locked_font)
            painter.drawText(locked_rect, Qt.AlignmentFlag.AlignCenter, QCoreApplication.translate('CVMethodGraphView', "ЗАБЛОКИРОВАНО"))

        body_font = painter.font()
        body_font.setBold(False)
        painter.setFont(body_font)
        painter.setPen(QColor(196, 205, 218))
        comment = str(self.frame.comment or "").strip() or QCoreApplication.translate('CVMethodGraphView', "Комментарий")
        painter.drawText(
            QRectF(12.0, self.header_h + 8.0, rect.width() - 24.0, rect.height() - self.header_h - 16.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
            comment,
        )

        if not self.is_locked():
            handle_rect = self.resize_handle_rect()
            handle_color = QColor(border_color)
            handle_fill = QColor(color)
            handle_fill.setAlpha(150 if self.isSelected() else 92)
            painter.setPen(QPen(handle_color, 1.0))
            painter.setBrush(QBrush(handle_fill))
            painter.drawRoundedRect(handle_rect, 4, 4)
            painter.setPen(QPen(QColor(238, 243, 250, 210), 1.0))
            painter.drawLine(
                handle_rect.right() - 8.0,
                handle_rect.bottom() - 3.0,
                handle_rect.right() - 3.0,
                handle_rect.bottom() - 8.0,
            )
            painter.drawLine(
                handle_rect.right() - 12.0,
                handle_rect.bottom() - 3.0,
                handle_rect.right() - 3.0,
                handle_rect.bottom() - 12.0,
            )
