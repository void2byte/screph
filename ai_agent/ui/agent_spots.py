"""The person points at places of an agent's frame, in the pixels of the source image.

Pointing changes neither the project nor a mask: the places only go along with a message to the agent.
"""

from __future__ import annotations

from collections.abc import Sequence
import math

from PySide6.QtCore import QCoreApplication, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPen, QWheelEvent
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QSizePolicy, QToolButton, QWidget

from ai_agent.chat.frame_read import AgentSpot
from screen_selector.cv.widgets.result_image_view import ResultImageView

translate = QCoreApplication.translate
POINT, RECT = "point", "rect"
MAX_SPOTS = 16
_COLORS = {"": QColor("#ffd23f"), "keep": QColor("#00d1b2"), "exclude": QColor("#ff8a3d")}


class SpotImageView(ResultImageView):
    """Places are painted over the scene, so that another picture or zoom does not lose them."""

    spot_drawn = Signal(str, object)  # kind and its points in the source
    touched = Signal()  # the person zooms, drags or points: the picture must not be replaced now

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._spots: tuple[AgentSpot, ...] = ()
        self._mode = ""
        self._scale, self._offset = (1.0, 1.0), (0, 0)  # of one pixel of the picture in the source
        self._from: QPointF | None = None
        self._to: QPointF | None = None

    def has_image(self) -> bool:
        return self._image is not None

    def set_source_grid(self, scale: tuple[float, float], offset: tuple[int, int]) -> None:
        self._scale, self._offset = scale, offset
        self.viewport().update()

    def set_spots(self, spots: Sequence[AgentSpot]) -> None:
        self._spots = tuple(spots)
        self.viewport().update()

    def set_spot_mode(self, mode: str) -> None:
        self._mode = mode
        self._from = self._to = None
        self.viewport().setCursor(Qt.CursorShape.CrossCursor if mode else Qt.CursorShape.OpenHandCursor)
        self.viewport().update()

    def _source_point(self, position: QPointF) -> QPointF:
        """Inside the picture, whatever the pointer does."""
        point = self.mapToScene(position.toPoint())
        width, height = self._image.width(), self._image.height()
        return QPointF(min(max(point.x(), 0.0), width) * self._scale[0] + self._offset[0],
                       min(max(point.y(), 0.0), height) * self._scale[1] + self._offset[1])

    def _inside(self, position: QPointF) -> bool:
        return self._image is not None and self.sceneRect().contains(self.mapToScene(position.toPoint()))

    def wheelEvent(self, event: QWheelEvent) -> None:
        self.touched.emit()
        super().wheelEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self.touched.emit()
        if self._mode and event.button() == Qt.MouseButton.LeftButton:
            if self._inside(event.position()):
                self._from = self._to = self._source_point(event.position())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._from is not None:
            self._to = self._source_point(event.position())
            self.viewport().update()
            self._emit_hovered_pixel(event.position())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._from is None or event.button() != Qt.MouseButton.LeftButton:
            super().mouseReleaseEvent(event)
            return
        start, end = self._from, self._source_point(event.position())
        self._from = self._to = None
        event.accept()
        self.viewport().update()
        if self._mode == POINT:
            self.spot_drawn.emit(POINT, (self._pixel(end),))
            return
        # Every touched pixel belongs to the rectangle; its right and bottom edges are not included.
        left, right = sorted((start.x(), end.x()))
        top, bottom = sorted((start.y(), end.y()))
        box = (math.floor(left), math.floor(top)), (math.ceil(right), math.ceil(bottom))
        if box[1][0] - box[0][0] > 1 and box[1][1] - box[0][1] > 1:  # not a click
            self.spot_drawn.emit(RECT, box)

    def _pixel(self, point: QPointF) -> tuple[int, int]:
        last = (self._offset[0] + self._image.width() * self._scale[0] - 1,
                self._offset[1] + self._image.height() * self._scale[1] - 1)
        return min(math.floor(point.x()), math.floor(last[0])), min(math.floor(point.y()), math.floor(last[1]))

    def _on_screen(self, x: float, y: float) -> QPointF:
        scene = QPointF((x - self._offset[0]) / self._scale[0], (y - self._offset[1]) / self._scale[1])
        return self.viewportTransform().map(scene)

    def drawForeground(self, painter: QPainter, rect: QRectF) -> None:
        super().drawForeground(painter, rect)
        if self._image is None or not (self._spots or self._from is not None):
            return
        painter.save()
        painter.resetTransform()  # lines and numbers keep their size at any zoom
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        for number, spot in enumerate(self._spots, 1):
            self._draw_spot(painter, spot, str(number))
        if self._from is not None and self._mode == RECT:
            painter.setPen(QPen(_COLORS[""], 1.5, Qt.PenStyle.DashLine))
            painter.drawRect(QRectF(self._on_screen(self._from.x(), self._from.y()),
                                    self._on_screen(self._to.x(), self._to.y())).normalized())
        painter.restore()

    def _draw_spot(self, painter: QPainter, spot: AgentSpot, number: str) -> None:
        color = _COLORS[spot.intent]
        if spot.kind == RECT:
            box = QRectF(self._on_screen(*spot.points[0]), self._on_screen(*spot.points[1]))
        else:
            x, y = spot.points[0]
            box = QRectF(self._on_screen(x, y), self._on_screen(x + 1, y + 1))  # the pixel itself
            center = box.center()
            lines = [(center + QPointF(dx * 5, dy * 5), center + QPointF(dx * 12, dy * 12))
                     for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))]
            for ink, width in ((QColor(0, 0, 0, 170), 4), (color, 2)):
                painter.setPen(QPen(ink, width))
                for start, end in lines:
                    painter.drawLine(start, end)
        for ink, width in ((QColor(0, 0, 0, 170), 4), (color, 2)):
            painter.setPen(QPen(ink, width))
            painter.drawRect(box)
        label = QRectF(painter.fontMetrics().boundingRect(number)).adjusted(-3, -1, 3, 1)
        label.moveBottomLeft(box.topRight() + QPointF(4, -4))
        painter.fillRect(label, color)
        painter.setPen(QColor("black"))
        painter.drawText(label, Qt.AlignmentFlag.AlignCenter, number)


def spot_text(spot: AgentSpot) -> str:
    x, y = spot.points[0]
    text = f"x {x}, y {y}"
    if spot.kind == RECT:
        text += f", {spot.points[1][0] - x}×{spot.points[1][1] - y}"
    intent = {"keep": translate("AgentSpotBar", "оставить"),
              "exclude": translate("AgentSpotBar", "исключить")}.get(spot.intent)
    return f"{text} ({intent})" if intent else text


class AgentSpotBar(QWidget):
    """One row under the picture. It is always there, so pointing does not move the picture."""

    mode_changed = Signal(str)
    clear_requested = Signal()
    send_requested = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("agentSpotBar")
        self._spots: tuple[AgentSpot, ...] = ()
        self._refusal = ""
        self.buttons = {mode: QToolButton(self) for mode in (POINT, RECT)}
        self.intent = QComboBox(self)
        self.intent.setObjectName("agentSpotIntent")
        self.intent.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        for value in ("", "keep", "exclude"):
            self.intent.addItem("", value)
        self.intent.hide()
        self.note = QLabel(self)
        self.note.setObjectName("agentSpotNote")
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.clear_button = QToolButton(self)
        self.clear_button.setObjectName("agentSpotClear")
        self.send_button = QToolButton(self)
        self.send_button.setObjectName("agentSpotSend")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        for mode, button in self.buttons.items():
            button.setObjectName("agentSpotPoint" if mode == POINT else "agentSpotRect")
            button.setCheckable(True)
            button.clicked.connect(
                lambda _checked=False, button=button, mode=mode: self.set_mode(mode if button.isChecked() else ""))
            row.addWidget(button)
        row.addWidget(self.intent)
        row.addWidget(self.note, 1)
        row.addWidget(self.clear_button)
        row.addWidget(self.send_button)
        self.clear_button.clicked.connect(self.clear_requested)
        self.send_button.clicked.connect(self.send_requested)
        self.retranslate_ui()
        self._update()

    def retranslate_ui(self) -> None:
        self.buttons[POINT].setText(translate("AgentSpotBar", "Точка"))
        self.buttons[RECT].setText(translate("AgentSpotBar", "Рамка"))
        self.clear_button.setText(translate("AgentSpotBar", "Убрать"))
        self.send_button.setText(translate("AgentSpotBar", "Сообщить агенту…"))
        for index, text in enumerate((translate("AgentSpotBar", "Замечание"), translate("AgentSpotBar", "Оставить"),
                                      translate("AgentSpotBar", "Исключить"))):
            self.intent.setItemText(index, text)
        self.intent.setToolTip(translate(
            "AgentSpotBar", "О чём просить агента в следующем указанном месте. Маска и проект не изменятся"))

    def mode(self) -> str:
        return next((mode for mode, button in self.buttons.items() if button.isChecked()), "")

    def set_mode(self, mode: str) -> None:
        for key, button in self.buttons.items():
            button.setChecked(key == mode)
        self.mode_changed.emit(mode)

    def offer(self, refusal: str, *, mask: bool) -> None:
        """``refusal`` says why nothing can be pointed at here."""
        self._refusal = refusal
        self.intent.setVisible(mask)
        if not mask:
            self.intent.setCurrentIndex(0)
        if refusal and self.mode():
            self.set_mode("")
        self._update()

    def set_spots(self, spots: Sequence[AgentSpot]) -> None:
        self._spots = tuple(spots)
        self._update()

    def _update(self) -> None:
        full = len(self._spots) >= MAX_SPOTS
        for button in self.buttons.values():
            button.setEnabled(not self._refusal and not full)
            button.setToolTip(self._refusal or translate(
                "AgentSpotBar", "Указать место агенту. Кадр, выделение и проект не изменятся"))
        if full and self.mode():
            self.set_mode("")
        text = "; ".join(f"{number}: {spot_text(spot)}" for number, spot in enumerate(self._spots, 1))
        self.note.setText(text)
        self.note.setToolTip(text.replace("; ", "\n"))
        self.clear_button.setEnabled(bool(self._spots))
        self.send_button.setEnabled(bool(self._spots) and not self._refusal)
        self.send_button.setToolTip(self._refusal or translate(
            "AgentSpotBar", "Написать агенту об этих местах. Изображение само не прикладывается"))

    def spot(self, kind: str, points: tuple[tuple[int, int], ...], material: str = "frame") -> AgentSpot:
        return AgentSpot(kind, points, self.intent.currentData() if not self.intent.isHidden() else "", material)


__all__ = ["AgentSpotBar", "MAX_SPOTS", "POINT", "RECT", "SpotImageView", "spot_text"]
