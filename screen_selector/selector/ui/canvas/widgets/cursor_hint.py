"""A pane-owned, pointer-transparent keycap and action HUD below the cursor."""

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QFont, QPainter, QPainterPath, QPalette, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from screen_selector.selector.ui.canvas.interaction.gesture_hints import cursor_hint
from screen_selector.selector.ui.canvas.widgets.outlined_text import (
    OUTLINE_WIDTH,
    TEXT_FILL,
    TEXT_OUTLINE,
    draw_outlined_line,
)


class CanvasCursorHint(QWidget):
    GAP = 24
    ROW = 26

    def __init__(self, view):
        super().__init__(view)
        self.setObjectName("canvasCursorActionHint")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.pointer_active = False
        self.controller = None
        self.hint = None
        font = QFont(self.font())
        font.setWeight(QFont.Weight.DemiBold)
        self.setFont(font)
        self.hide()

    def dismiss(self):
        self.pointer_active = False
        self.hide()

    def refresh_current(self):
        if self.controller is not None:
            self.refresh(self.controller)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in {QEvent.Type.LanguageChange, QEvent.Type.FontChange, QEvent.Type.PaletteChange}:
            self.refresh_current()

    def refresh(self, controller):
        self.controller = controller
        view = self.parentWidget()
        state = view.input_state()
        if (
            not view.cursor_hints_enabled
            or not self.pointer_active or view.projection_read_only
            or controller.document_tool_handler is not None
            or state.space_pan_active or state.is_panning or state.profile_line_enabled
        ):
            self.hide()
            return
        hint = cursor_hint(controller)
        if hint is None:
            self.hint = None
            self.hide()
            return
        self.hint = hint
        primary = self._width(hint.key, hint.text)
        secondary = sum(self._width(item.key, item.text) for item in hint.alternatives)
        width = max(primary, secondary) + 12
        height = self.ROW * (2 if hint.alternatives else 1) + 6
        point = view.map_canvas_to_widget(controller.current_mouse_pos).toPoint()
        viewport = view.visibleRegion().boundingRect()
        top = point.y() + self.GAP
        # Never flip the hint above the pointer or cover its hit target.
        if not viewport.contains(point) or top + height > viewport.bottom() or width > viewport.width():
            self.hide()
            return
        self.setAccessibleName(" ".join(filter(None, (hint.key, hint.text))))
        self.setAccessibleDescription("; ".join(
            " ".join(filter(None, (item.key, item.text))) for item in hint.alternatives
        ))
        self.resize(width, height)
        self.move(max(viewport.left(), min(point.x() + 12, viewport.right() - width)), top)
        self.show()
        self.raise_()
        if not view.frame_action_hint.has_status:
            view.frame_action_hint.hide()
        self.update()

    def _width(self, key, text):
        metrics = self.fontMetrics()
        return (metrics.horizontalAdvance(key) + 15 if key else 0) + 24 + metrics.horizontalAdvance(text) + 12

    def paintEvent(self, event):
        hint = self.hint
        if hint is None:
            return
        painter = QPainter(self)
        try:
            # No panel behind the HUD: it would hide the markup under the
            # pointer. Text and icons carry their own outline instead.
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            self._draw_action(painter, 6, 3, hint.key, hint.action, hint.text, hint.shape, active=bool(hint.key))
            x = 6
            for item in hint.alternatives:
                self._draw_action(painter, x, 3 + self.ROW, item.key, item.icon, item.text, item.shape or hint.shape)
                x += self._width(item.key, item.text)
        finally:
            painter.end()

    def _draw_action(self, painter, x, y, key, icon, text, shape, *, active=False):
        palette = self.palette()
        if key:
            # A keycap is a small solid chip by design: it reads as a key.
            width = self.fontMetrics().horizontalAdvance(key) + 10
            painter.setPen(QPen(TEXT_OUTLINE, 1))
            painter.setBrush(palette.color(QPalette.ColorRole.Highlight if active else QPalette.ColorRole.Button))
            painter.drawRoundedRect(QRectF(x, y + 3, width, 20), 3, 3)
            painter.setPen(palette.color(QPalette.ColorRole.HighlightedText if active else QPalette.ColorRole.ButtonText))
            painter.drawText(QRectF(x, y + 3, width, 20), Qt.AlignmentFlag.AlignCenter, key)
            x += width + 5
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for color, pen_width in ((TEXT_OUTLINE, 1.4 + OUTLINE_WIDTH - 1), (TEXT_FILL, 1.4)):
            pen = QPen(color, pen_width)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.save()
            painter.translate(x + 1, y + 4)
            self._icon(painter, icon, shape)
            painter.restore()
        draw_outlined_line(
            painter,
            QRectF(x + 24, y, self.fontMetrics().horizontalAdvance(text) + 2, self.ROW),
            text,
            self.font(),
        )

    @staticmethod
    def _icon(painter, icon, shape):
        if icon == "create":
            rect = QRectF(1, 2, 12, 11)
            if shape == "ellipse":
                painter.drawEllipse(rect)
            elif shape == "polygon":
                painter.drawPolygon(QPolygonF([QPointF(2, 12), QPointF(1, 5), QPointF(8, 1), QPointF(13, 9)]))
            elif shape in {"path", "magnetic_path"}:
                path = QPainterPath(QPointF(1, 11))
                path.cubicTo(13, -4, 16, 17, 4, 13)
                painter.drawPath(path)
            elif shape == "point":
                painter.drawEllipse(QRectF(4, 5, 4, 4))
            else:
                painter.drawRect(rect)
            painter.drawLine(12, 14, 20, 14)
            painter.drawLine(16, 10, 16, 18)
        elif icon in {"move", "axis"}:
            painter.drawLine(1, 9, 19, 9)
            painter.drawPolyline(QPolygonF([QPointF(5, 5), QPointF(1, 9), QPointF(5, 13)]))
            painter.drawPolyline(QPolygonF([QPointF(15, 5), QPointF(19, 9), QPointF(15, 13)]))
            if icon == "move":
                painter.drawLine(10, 1, 10, 17)
                painter.drawPolyline(QPolygonF([QPointF(6, 5), QPointF(10, 1), QPointF(14, 5)]))
                painter.drawPolyline(QPolygonF([QPointF(6, 13), QPointF(10, 17), QPointF(14, 13)]))
        elif icon in {"resize", "proportions"}:
            painter.drawLine(2, 15, 17, 1)
            painter.drawPolyline(QPolygonF([QPointF(2, 9), QPointF(2, 15), QPointF(8, 15)]))
            painter.drawPolyline(QPolygonF([QPointF(11, 1), QPointF(17, 1), QPointF(17, 7)]))
        elif icon == "select":
            painter.drawPolygon(QPolygonF([QPointF(3, 1), QPointF(3, 16), QPointF(7, 12), QPointF(12, 17), QPointF(15, 14), QPointF(10, 9), QPointF(16, 8)]))
        elif icon == "marquee":
            pen = painter.pen()
            pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.drawRect(QRectF(1, 2, 17, 13))
        elif icon == "cycle":
            painter.drawRect(QRectF(1, 1, 12, 10))
            painter.drawRect(QRectF(6, 6, 12, 10))
        elif icon == "cancel":
            painter.drawLine(3, 3, 15, 15)
            painter.drawLine(3, 15, 15, 3)
        elif icon == "blocked":
            painter.drawEllipse(QRectF(1, 1, 16, 16))
            painter.drawLine(4, 14, 14, 4)
        elif icon == "finish":
            painter.drawPolyline(QPolygonF([QPointF(2, 9), QPointF(7, 14), QPointF(17, 2)]))
        elif icon == "relation":
            painter.drawEllipse(QRectF(0, 12, 5, 5))
            painter.drawLine(5, 12, 17, 1)
            painter.drawPolyline(QPolygonF([QPointF(11, 1), QPointF(17, 1), QPointF(17, 7)]))
