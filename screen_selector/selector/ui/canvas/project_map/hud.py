"""Orientation controls of the Canvas map: where am I, how do I get back.

The widgets are siblings of the Canvas inside the scroll area viewport, above
the image. They hold no map state; the layer pushes text and enabled states.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QPainter, QPalette, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QToolButton, QWidget

from ui_common.compact_icons import set_compact_icon

from .style import Palette


def _button(parent, name: str) -> QToolButton:
    button = QToolButton(parent)
    button.setObjectName(name)
    button.setAutoRaise(True)
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    return button


class _Bar(QFrame):
    """A rounded translucent bar that stays readable over any image."""

    def __init__(self, parent, name: str):
        super().__init__(parent)
        self.setObjectName(name)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.setAutoFillBackground(False)

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            color = self.palette().window().color()
            color.setAlphaF(0.92)
            painter.setPen(QPen(self.palette().mid().color(), 1))
            painter.setBrush(color)
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 6, 6)


class MapHud(_Bar):
    back = Signal()
    home = Signal()
    fit = Signal()
    collapse = Signal()
    overview = Signal(bool)

    def __init__(self, parent):
        super().__init__(parent, "canvasProjectMapHud")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 2, 8, 2)
        layout.setSpacing(1)
        self.back_button = _button(self, "canvasProjectMapBack")
        self.home_button = _button(self, "canvasProjectMapHome")
        self.fit_button = _button(self, "canvasProjectMapFit")
        self.overview_button = _button(self, "canvasProjectMapOverview")
        self.overview_button.setCheckable(True)
        self.collapse_button = _button(self, "canvasProjectMapCollapse")
        self.view_button = _button(self, "canvasProjectMapViews")
        self.view_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.view_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        for button in (self.back_button, self.home_button, self.fit_button, self.overview_button,
                       self.collapse_button):
            layout.addWidget(button)
        layout.addSpacing(6)
        self.place = QLabel(self)
        self.place.setObjectName("canvasProjectMapPlace")
        self.place.setTextFormat(Qt.TextFormat.PlainText)
        self.place.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.place)
        layout.addSpacing(6)
        layout.addWidget(self.view_button)
        self.status = QLabel(self)
        self.status.setObjectName("canvasProjectMapStatus")
        layout.addSpacing(4)
        layout.addWidget(self.status)
        self.status_button = _button(self, "canvasProjectMapStatusAction")
        self.status_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        layout.addWidget(self.status_button)
        self.back_button.clicked.connect(self.back)
        self.home_button.clicked.connect(self.home)
        self.fit_button.clicked.connect(self.fit)
        self.overview_button.clicked.connect(self.overview)
        self.collapse_button.clicked.connect(self.collapse)
        self._place_text = ""
        self.retranslate()

    def retranslate(self):
        set_compact_icon(self.back_button, self.tr("Назад"), glyph="chevron-left",
                         tooltip=self.tr("Вернуться к предыдущему центру карты (Backspace)"))
        set_compact_icon(self.home_button, self.tr("К текущему кадру"), glyph="target",
                         tooltip=self.tr("Показать кадр, открытый на холсте (Home)"))
        set_compact_icon(self.fit_button, self.tr("Вся сцена"), glyph="fit",
                         tooltip=self.tr("Показать все объекты карты (F)"))
        set_compact_icon(self.overview_button, self.tr("Обзор карты"), glyph="layers",
                         tooltip=self.tr("Карта ведёт камеру сама: свободное перемещение и масштаб.\n"
                                         "Колесо назад на наименьшем масштабе холста делает то же."))
        set_compact_icon(self.collapse_button, self.tr("Свернуть ветки"), glyph="frames-all",
                         tooltip=self.tr("Сложить развёрнутые ветки обратно в стопки превью"))
        self.view_button.setToolTip(self.tr("Что показывает карта"))

    def set_place(self, text: str):
        self._place_text = text
        self._elide()

    def set_view_title(self, text: str):
        self.view_button.setText(text)

    def set_status(self, text: str, action: str = "", *, tooltip: str = ""):
        self.status.setText(text)
        self.status.setToolTip(tooltip or text)
        self.status.setVisible(bool(text))
        self.status_button.setText(action)
        self.status_button.setVisible(bool(action))

    def _elide(self):
        metrics = self.place.fontMetrics()
        limit = max(80, self.parentWidget().width() // 3) if self.parentWidget() else 240
        self.place.setText(metrics.elidedText(self._place_text, Qt.TextElideMode.ElideMiddle, limit))
        self.place.setToolTip(self._place_text)
        self.adjustSize()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate()


class AgentBanner(_Bar):
    restore = Signal()

    def __init__(self, parent):
        super().__init__(parent, "canvasProjectMapAgent")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 3, 4, 3)
        layout.setSpacing(8)
        self.text = QLabel(self)
        self.text.setObjectName("canvasProjectMapAgentText")
        layout.addWidget(self.text)
        self.button = QToolButton(self)
        self.button.setObjectName("canvasProjectMapAgentRestore")
        self.button.setAutoRaise(True)
        self.button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.button.clicked.connect(self.restore)
        layout.addWidget(self.button)
        self.retranslate()

    def retranslate(self):
        self.button.setText(self.tr("Вернуть мой вид"))
        self.button.setToolTip(self.tr("Закончить показ агента и вернуть собственные настройки карты"))

    def set_text(self, text: str):
        self.text.setText(text)
        self.adjustSize()

    def paintEvent(self, event):
        super().paintEvent(event)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(Palette(self.palette()).category("agent"), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 6, 6)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate()


class MiniMap(QWidget):
    """Every laid out node as a dot and the visible part of the map as a frame."""

    jump = Signal(QPointF)  # world point

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("canvasProjectMapMiniMap")
        self.setFixedSize(QSize(188, 112))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._points: dict[str, QPolygonF] = {}
        self._backdrop = None
        self._content = QRectF()
        self._view = QRectF()
        self._bounds = QRectF()

    def set_points(self, points):
        self._backdrop = None
        self._points.clear()
        for point, kind in points:
            if kind not in self._points:
                self._points[kind] = QPolygonF()
            self._points[kind].append(point)
        bounds = QRectF()
        for group in self._points.values():
            bounds = bounds.united(group.boundingRect().adjusted(-0.8, -0.6, 0.8, 0.6))
        self._content = bounds
        self._bounds = QRectF()

    def set_view(self, view: QRectF):
        if self._view == view and not self._bounds.isNull():
            return
        self._view = QRectF(view)
        self._bounds = self._content.united(view).adjusted(-0.5, -0.5, 0.5, 0.5)
        self.update()

    def _transform(self):
        inner = QRectF(self.rect()).adjusted(6, 6, -6, -6)
        if self._bounds.isEmpty():
            return 1.0, QPointF()
        scale = min(inner.width() / self._bounds.width(), inner.height() / self._bounds.height())
        offset = inner.center() - self._bounds.center() * scale
        return scale, offset

    def _background(self, scale, offset):
        # Panning usually changes only the view rectangle, even when there
        # are hundreds of dots. Redraw those only when the transform changes.
        ratio = self.devicePixelRatioF()
        key = scale, offset, ratio, self.palette().cacheKey()
        if self._backdrop is not None and self._backdrop[0] == key:
            return self._backdrop[1]
        pixmap = QPixmap(self.size() * ratio)
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.GlobalColor.transparent)
        with QPainter(pixmap) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            palette = Palette(self.palette())
            background = self.palette().window().color()
            background.setAlphaF(0.9)
            painter.setPen(QPen(self.palette().mid().color(), 1))
            painter.setBrush(background)
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 6, 6)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            painter.translate(offset)
            painter.scale(scale, scale)
            for kind, points in self._points.items():
                painter.setPen(QPen(palette.kind(kind), 4 / scale))
                painter.drawPoints(points)
        self._backdrop = key, pixmap
        return pixmap

    def paintEvent(self, event):
        with QPainter(self) as painter:
            scale, offset = self._transform()
            painter.drawPixmap(0, 0, self._background(scale, offset))
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            accent = self.palette().color(QPalette.ColorGroup.Active, QPalette.ColorRole.Highlight)
            painter.setPen(QPen(accent, 1.5))
            view = QRectF(offset + self._view.topLeft() * scale, self._view.size() * scale)
            painter.drawRect(view)

    def mousePressEvent(self, event):
        scale, offset = self._transform()
        if scale:
            self.jump.emit((event.position() - offset) / scale)
        event.accept()

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.MouseButton.LeftButton:
            self.mousePressEvent(event)
