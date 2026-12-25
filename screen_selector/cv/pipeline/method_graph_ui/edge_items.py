from __future__ import annotations

"""Private scene items for rendered method-graph edges."""

from math import atan2, cos, sin
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt, QCoreApplication
from PySide6.QtGui import (
    QBrush,
    QColor,
    QPainter,
    QPainterPath,
    QPainterPathStroker,
    QPalette,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import QApplication, QGraphicsItem, QGraphicsPathItem

from .models import GraphEdgeSpec
from .runtime_visuals import (
    edge_semantic_label,
    edge_state_badge,
    edge_state_pen_style,
    payload_kind_badge,
    payload_kind_color,
)
from .text_formatting import plain_tooltip_html


class _EdgeItem(QGraphicsPathItem):
    def __init__(self, source_item: Any, target_item: Any, edge: GraphEdgeSpec):
        super().__init__()
        self.source_item = source_item
        self.target_item = target_item
        self.edge = edge
        self._runtime_entry: dict[str, object] = {}
        self._hovered = False
        self._delete_control_rect = QRectF()
        self.setZValue(-5.0)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setAcceptHoverEvents(True)
        self.setPen(QPen(QColor(118, 164, 255), 2.0))
        self.refresh_path()

    def set_runtime_entry(self, entry: dict[str, object] | None) -> None:
        self._runtime_entry = dict(entry or {})
        summary = str(self._runtime_entry.get("summary") or "").strip()
        kind = str(self._runtime_entry.get("kind") or "").strip()
        state = str(self._runtime_entry.get("state") or "").strip()
        reason = str(self._runtime_entry.get("reason") or "").strip()
        if summary:
            tooltip = f"{payload_kind_badge(kind)}: {summary}" if kind else summary
            if state:
                tooltip = f"{state}: {tooltip}"
            if reason:
                tooltip += f"\n{reason}"
            self.setToolTip(plain_tooltip_html(tooltip))
        elif bool(self._runtime_entry.get("inactive_runtime")):
            self.setToolTip(
                plain_tooltip_html(
                    QCoreApplication.translate("CVMethodGraphView", "Эта ветка была неактивна в последнем запуске графа обработки.")
                )
            )
        else:
            self.setToolTip("")
        self.update()

    def refresh_path(self) -> None:
        src = self.source_item.mapToScene(
            self.source_item.port_anchor(str(self.edge.source_port_key or ""), is_output=True)
        )
        dst = self.target_item.mapToScene(
            self.target_item.port_anchor(str(self.edge.target_port_key or ""), is_output=False)
        )
        dx = max((dst.x() - src.x()) * 0.5, 40.0)
        path = QPainterPath(src)
        path.cubicTo(
            QPointF(src.x() + dx, src.y()),
            QPointF(dst.x() - dx, dst.y()),
            dst,
        )
        self.setPath(path)

    def shape(self) -> QPainterPath:
        """Keep a generous hit area without making the visual connector heavy."""
        stroker = QPainterPathStroker()
        stroker.setWidth(18.0)
        shape = stroker.createStroke(self.path())
        if self.isSelected() or self._hovered:
            shape.addEllipse(self._delete_control_rect_for_midpoint())
        return shape

    def boundingRect(self) -> QRectF:
        return super().boundingRect().adjusted(-8.0, -38.0, 8.0, 10.0)

    def _delete_control_rect_for_midpoint(self) -> QRectF:
        midpoint = self.path().pointAtPercent(0.5)
        return QRectF(midpoint.x() - 9.0, midpoint.y() - 32.0, 18.0, 18.0)

    def hoverEnterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().hoverLeaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self._delete_control_rect.contains(event.pos())
        ):
            self._emit_detach_requested()
            event.accept()
            return
        super().mousePressEvent(event)

    def _emit_detach_requested(self) -> None:
        """Mirror the inline delete affordance from Image Pipes in our graph UI."""
        view_owner = getattr(self.source_item, "_view_owner", None)
        signal = getattr(view_owner, "connectionDetachRequested", None)
        emit = getattr(signal, "emit", None)
        edge_id = str(getattr(self.edge, "id", "") or "")
        if callable(emit) and edge_id:
            emit(edge_id)

    def paint(self, painter: QPainter, option, widget=None):
        palette = QApplication.palette()
        base_color = palette.color(QPalette.ColorRole.Base)
        text_color = palette.color(QPalette.ColorRole.Text)
        dim_text_color = palette.color(QPalette.ColorRole.PlaceholderText)
        runtime_kind = str(self._runtime_entry.get("kind") or "")
        inactive_runtime = bool(self._runtime_entry.get("inactive_runtime"))
        state = str(self._runtime_entry.get("state") or "").strip()
        is_active = bool(self._runtime_entry.get("active", not inactive_runtime))
        user_disabled = (not bool(getattr(self.source_item.node, "enabled", True))) or (not bool(getattr(self.target_item.node, "enabled", True)))
        color = payload_kind_color(runtime_kind, inactive=inactive_runtime or not is_active or user_disabled)
        pen_width = 2.6 if runtime_kind and is_active and not user_disabled else 1.6
        if state == "merged":
            pen_width = 3.0 if is_active else 1.8
        elif state == "fallback":
            pen_width = 2.8 if is_active else 1.8
        pen_style = edge_state_pen_style(state) if state else (Qt.PenStyle.DashLine if inactive_runtime or user_disabled else Qt.PenStyle.SolidLine)
        if self.isSelected():
            color = QColor(255, 213, 102)
            pen_width = 3.0
            pen_style = Qt.PenStyle.SolidLine
        self.setPen(QPen(color, pen_width, pen_style))
        painter.save()
        halo = QColor(color)
        halo.setAlpha(52 if not self.isSelected() else 96)
        painter.setPen(QPen(halo, pen_width + 5.0, Qt.PenStyle.SolidLine))
        painter.drawPath(self.path())
        painter.restore()
        super().paint(painter, option, widget)
        self._paint_direction_arrow(painter, color, pen_width)
        view_owner = getattr(self.source_item, "_view_owner", None)
        show_edge_labels = bool(getattr(view_owner, "_show_edge_labels", True))
        show_runtime_badges = bool(getattr(view_owner, "_show_runtime_badges", True))
        label = ""
        if show_runtime_badges and runtime_kind:
            label = payload_kind_badge(runtime_kind)
        elif show_runtime_badges and inactive_runtime:
            label = "IDLE"
        semantic_label = edge_semantic_label(self.edge, self.source_item.node, self.target_item.node) if show_edge_labels else ""
        midpoint = self.path().pointAtPercent(0.5)
        state_badge = edge_state_badge(state) if show_runtime_badges else ""
        painter.setPen(Qt.PenStyle.NoPen)
        font = painter.font()
        font.setBold(True)
        font.setPointSize(max(font.pointSize() - 1, 8))
        painter.setFont(font)
        text_parts = []
        if semantic_label:
            text_parts.append(semantic_label)
        if label:
            text_parts.append(label)
        text = " · ".join(text_parts) if text_parts else ""
        if state_badge:
            text = f"{text}/{state_badge}" if text else state_badge
        if text:
            dot_diameter = 7.0
            badge_width = max(
                46.0,
                float(painter.fontMetrics().horizontalAdvance(text) + 26 + dot_diameter),
            )
            badge_rect = QRectF(
                midpoint.x() - badge_width / 2.0,
                midpoint.y() - 10.0,
                badge_width,
                20.0,
            )
            badge_background = QColor(base_color)
            badge_background.setAlpha(228)
            painter.setBrush(QBrush(badge_background))
            painter.drawRoundedRect(badge_rect, 10, 10)
            dot_color = QColor(color)
            dot_color.setAlpha(255 if is_active else 140)
            painter.setBrush(QBrush(dot_color))
            painter.drawEllipse(
                QPointF(badge_rect.left() + 11.0, badge_rect.center().y()),
                dot_diameter / 2.0,
                dot_diameter / 2.0,
            )
            painter.setPen(
                text_color
                if is_active
                else dim_text_color
            )
            painter.drawText(
                badge_rect.adjusted(18.0, 0.0, -6.0, 0.0),
                Qt.AlignmentFlag.AlignCenter,
                text,
            )

        self._delete_control_rect = QRectF()
        if self.isSelected() or self._hovered:
            self._delete_control_rect = self._delete_control_rect_for_midpoint()
            painter.setPen(QPen(QColor(255, 255, 255, 80), 1.0))
            painter.setBrush(QBrush(QColor(92, 38, 45, 238)))
            painter.drawEllipse(self._delete_control_rect)
            painter.setPen(QColor(255, 236, 238))
            close_font = painter.font()
            close_font.setBold(True)
            close_font.setPointSize(max(close_font.pointSize(), 9))
            painter.setFont(close_font)
            painter.drawText(
                self._delete_control_rect,
                Qt.AlignmentFlag.AlignCenter,
                "×",
            )

    def _paint_direction_arrow(
        self,
        painter: QPainter,
        color: QColor,
        pen_width: float,
    ) -> None:
        """Draw a compact target arrow without hiding the target port itself."""
        path = self.path()
        if path.isEmpty():
            return
        tip = path.pointAtPercent(0.975)
        tail = path.pointAtPercent(0.935)
        angle = atan2(tip.y() - tail.y(), tip.x() - tail.x())
        size = max(7.0, pen_width * 3.2)
        left = QPointF(
            tip.x() - size * cos(angle - 0.55),
            tip.y() - size * sin(angle - 0.55),
        )
        right = QPointF(
            tip.x() - size * cos(angle + 0.55),
            tip.y() - size * sin(angle + 0.55),
        )
        arrow_color = QColor(color)
        arrow_color.setAlpha(235)
        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(arrow_color))
        painter.drawPolygon(QPolygonF((tip, left, right)))
        painter.restore()


class _DragEdgeItem(QGraphicsPathItem):
    def __init__(self):
        super().__init__()
        self.setZValue(40.0)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self._color = QColor(118, 164, 255)
        self._start_is_output = True
        self._update_pen()

    def _update_pen(self) -> None:
        self.setPen(QPen(self._color, 2.2, Qt.PenStyle.DashLine))

    def set_preview(self, start: QPointF, end: QPointF, *, start_is_output: bool, color: QColor) -> None:
        self._color = QColor(color)
        self._start_is_output = bool(start_is_output)
        self._update_pen()
        dx = max(abs(end.x() - start.x()) * 0.5, 40.0)
        start_dx = dx if self._start_is_output else -dx
        end_dx = -dx if self._start_is_output else dx
        path = QPainterPath(start)
        path.cubicTo(
            QPointF(start.x() + start_dx, start.y()),
            QPointF(end.x() + end_dx, end.y()),
            end,
        )
        self.setPath(path)
