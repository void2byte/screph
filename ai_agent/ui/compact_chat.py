"""A translucent projection of the current Agent answer, without task authority."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor, QIcon, QPainter, QPainterPath, QPalette, QPen, QPixmap,
    QTextCharFormat, QTextCursor, QTextOption,
)
from PySide6.QtWidgets import (
    QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QSizePolicy, QStyle, QTextEdit, QToolButton,
    QVBoxLayout, QWidget,
)

from ui_common.agents_stop import AgentsStoppedRow


MAX_RESPONSE_CHARACTERS = 400


def compact_response(text: str) -> str:
    """Keep the answer's tail, with truncation included in the display limit."""
    text = str(text or "")
    return "…" + text[-(MAX_RESPONSE_CHARACTERS - 1):] if len(text) > MAX_RESPONSE_CHARACTERS else text


def compact_chat_geometry(
    available: QRect, owner: QRect, avoid: QRect, preferred: QSize, minimum: QSize,
    *, gap: int = 12,
) -> QRect | None:
    """Fit in screen coordinates without covering the actual action target.

    A narrow free strip may reduce the text viewport, but never the controls.
    If the target occupies the entire usable screen, there is no safe position.
    """
    bounds = available.adjusted(gap, gap, -gap, -gap)
    if bounds.width() < minimum.width() or bounds.height() < minimum.height():
        return None
    obstacle = avoid.adjusted(-gap, -gap, gap, gap).intersected(bounds) if not avoid.isEmpty() else QRect()
    spaces = [bounds] if obstacle.isEmpty() else [
        QRect(bounds.left(), bounds.top(), obstacle.left() - bounds.left(), bounds.height()),
        QRect(obstacle.right() + 1, bounds.top(), bounds.right() - obstacle.right(), bounds.height()),
        QRect(bounds.left(), bounds.top(), bounds.width(), obstacle.top() - bounds.top()),
        QRect(bounds.left(), obstacle.bottom() + 1, bounds.width(), bounds.bottom() - obstacle.bottom()),
    ]
    anchor = owner.bottomRight() if not owner.isEmpty() else bounds.bottomRight()
    candidates = []
    for space in spaces:
        if space.width() < minimum.width() or space.height() < minimum.height():
            continue
        width = min(preferred.width(), space.width())
        height = min(preferred.height(), space.height())
        x = max(space.left(), min(anchor.x() - width - gap, space.right() - width + 1))
        y = max(space.top(), min(anchor.y() - height - gap, space.bottom() - height + 1))
        rect = QRect(x, y, width, height)
        distance = (rect.bottomRight() - anchor).manhattanLength()
        candidates.append((width * height, -distance, rect))
    return max(candidates, key=lambda item: item[:2])[2] if candidates else None


class AgentCompactChat(QWidget):
    """A Selector-owned tool window; hiding the full workspace cannot hide it."""

    restore_requested = Signal()
    stop_requested = Signal()
    transparency_changed = Signal(bool)
    closed = Signal()

    def __init__(self, owner: QWidget) -> None:
        super().__init__(owner, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setObjectName("agent_compact_chat")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._text = ""
        self._streaming = False
        self._transparent = False
        self._text_shadows = []
        self._outline_color = QColor(0, 0, 0, 235)
        self._follow_bottom = True
        self._updating_text = False
        self._layout_pending = False
        self._scroll_timer = QTimer(self)
        self._scroll_timer.setSingleShot(True)
        self._scroll_timer.timeout.connect(self._settle_text_layout)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 12)
        layout.setSpacing(6)
        header = QHBoxLayout()
        self.title_label = QLabel(self)
        self.title_label.setObjectName("agent_compact_title")
        header.addWidget(self.title_label)
        header.addStretch(1)
        self.restore_button = QToolButton(self)
        self.restore_button.setObjectName("agent_compact_restore")
        self.restore_button.setAutoRaise(True)
        self.restore_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.restore_button.clicked.connect(self.restore_requested)
        header.addWidget(self.restore_button)
        self.transparency_button = QToolButton(self)
        self.transparency_button.setObjectName("agent_compact_transparency")
        self.transparency_button.setIconSize(QSize(16, 16))
        self.transparency_button.setAutoRaise(True)
        self.transparency_button.setCheckable(True)
        self.transparency_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.transparency_button.toggled.connect(self.set_transparent)
        header.addWidget(self.transparency_button)
        self.stop_button = QToolButton(self)
        self.stop_button.setObjectName("agent_compact_stop")
        self.stop_button.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_MediaStop))
        self.stop_button.setAutoRaise(True)
        self.stop_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.stop_button.clicked.connect(self.stop_requested)
        header.addWidget(self.stop_button)
        layout.addLayout(header)
        self.text_view = QTextEdit(self)
        self.text_view.setObjectName("agent_compact_text")
        self.text_view.setReadOnly(True)
        self.text_view.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.text_view.setFrameShape(QFrame.Shape.NoFrame)
        self.text_view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.text_view.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.text_view.document().setDocumentMargin(0)
        self.text_view.verticalScrollBar().valueChanged.connect(self._scroll_changed)
        self.text_view.verticalScrollBar().rangeChanged.connect(self._scroll_range_changed)
        self.text_view.verticalScrollBar().actionTriggered.connect(self._user_scroll)
        self.text_view.verticalScrollBar().sliderPressed.connect(self._user_scroll)
        self.text_view.viewport().installEventFilter(self)
        self.text_view.verticalScrollBar().installEventFilter(self)
        self.text_view.setStyleSheet("QTextEdit#agent_compact_text { background: transparent; }")
        self.text_view.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        layout.addWidget(self.text_view, 1)
        layout.addWidget(AgentsStoppedRow(self))
        for widget in (self.title_label, self.restore_button, self.transparency_button,
                       self.stop_button, self.text_view):
            effect = QGraphicsDropShadowEffect(widget)
            effect.setOffset(0, 0)
            effect.setBlurRadius(2)
            effect.setEnabled(False)
            widget.setGraphicsEffect(effect)
            self._text_shadows.append(effect)
        self._update_shadow_color()
        self.retranslate_ui()
        self._update_text_minimum()

    def _update_text_minimum(self) -> None:
        metrics = self.text_view.fontMetrics()
        self.text_view.setMinimumSize(metrics.averageCharWidth() * 24, metrics.lineSpacing() * 3)

    def sizeHint(self) -> QSize:
        metrics = self.text_view.fontMetrics()
        return QSize(max(self.minimumSizeHint().width(), metrics.averageCharWidth() * 52),
                     self.minimumSizeHint().height() + metrics.lineSpacing() * 3)

    @property
    def transparent(self) -> bool:
        return self._transparent

    def set_transparent(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if self.transparency_button.isChecked() != enabled:
            self.transparency_button.setChecked(enabled)
            return
        if self._transparent == enabled:
            return
        self._transparent = enabled
        for effect in self._text_shadows:
            effect.setEnabled(enabled and effect.parent() is self.text_view)
        self.title_label.setVisible(not enabled)
        for button in (self.restore_button, self.transparency_button, self.stop_button):
            button.setAutoRaise(not enabled)
        self._format_text()
        self.update()
        self.transparency_changed.emit(enabled)

    def _update_shadow_color(self) -> None:
        # An opposite-colour halo keeps glyphs readable over either Canvas
        # background without painting a rectangle behind the text.
        light_text = self.text_view.palette().color(QPalette.ColorRole.Text).lightness() >= 128
        color = QColor(0, 0, 0, 235) if light_text else QColor(255, 255, 255, 235)
        self._outline_color = color
        for effect in self._text_shadows:
            effect.setColor(color)
        self._format_text()
        self._update_transparency_icon()

    def _format_text(self) -> None:
        text_format = QTextCharFormat()
        text_format.setForeground(self.text_view.palette().color(QPalette.ColorRole.Text))
        pen = QPen(self._outline_color, .35) if self._transparent else QPen(Qt.PenStyle.NoPen)
        text_format.setTextOutline(pen)
        cursor = QTextCursor(self.text_view.document())
        cursor.select(QTextCursor.SelectionType.Document)
        cursor.mergeCharFormat(text_format)

    def _update_transparency_icon(self) -> None:
        # A painted icon also works when the offscreen platform has no symbol
        # fallback font. Logical coordinates follow the window's current DPR.
        ratio = self.devicePixelRatioF()
        pixmap = QPixmap(round(16 * ratio), round(16 * ratio))
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = self.text_view.palette().color(QPalette.ColorRole.Text)
        ellipse = QRectF(3, 3, 10, 10)
        painter.setPen(QPen(color, 1.2))
        painter.drawEllipse(ellipse)
        clip = QPainterPath()
        clip.addEllipse(ellipse)
        painter.setClipPath(clip)
        painter.fillRect(QRectF(3, 3, 5, 10), color)
        painter.end()
        self.transparency_button.setIcon(QIcon(pixmap))

    def set_response(self, text: str, *, streaming: bool = False) -> None:
        text = compact_response(text)
        if (text, streaming) == (self._text, self._streaming):
            return
        self._text, self._streaming = text, streaming
        scrollbar = self.text_view.verticalScrollBar()
        previous = scrollbar.value()
        self._updating_text = True
        try:
            self.text_view.setPlainText(text or self.tr("Ответ агента появится здесь"))
            self._format_text()
            scrollbar.setValue(scrollbar.maximum() if self._follow_bottom else min(previous, scrollbar.maximum()))
        finally:
            self._updating_text = False

    def _scroll_changed(self, value: int) -> None:
        if not self._updating_text and not self._layout_pending:
            self._follow_bottom = value >= self.text_view.verticalScrollBar().maximum() - 2

    def _scroll_range_changed(self, _minimum: int, maximum: int) -> None:
        self._layout_pending = True
        if self._follow_bottom and not self._updating_text:
            # Initial show/layout and DPI resizing may publish the range after
            # set_response. Follow it without treating this move as user scroll.
            self._updating_text = True
            try:
                self.text_view.verticalScrollBar().setValue(maximum)
            finally:
                self._updating_text = False
        self._scroll_timer.start(0)

    def _settle_text_layout(self) -> None:
        self._layout_pending = False
        if self._follow_bottom:
            self._updating_text = True
            try:
                self.text_view.verticalScrollBar().setValue(self.text_view.verticalScrollBar().maximum())
            finally:
                self._updating_text = False

    def _user_scroll(self, *_args) -> None:
        self._layout_pending = False
        self._scroll_timer.stop()

    def eventFilter(self, watched, event) -> bool:
        if hasattr(self, "_scroll_timer") and event.type() in {
                QEvent.Type.Wheel, QEvent.Type.MouseButtonPress, QEvent.Type.KeyPress}:
            self._user_scroll()
        return super().eventFilter(watched, event)

    def retranslate_ui(self) -> None:
        self.setWindowTitle(self.tr("Компактный чат агента"))
        self.setAccessibleName(self.tr("Компактный чат агента"))
        self.title_label.setText(self.tr("Агент"))
        self.restore_button.setText(self.tr("Открыть чат"))
        self.restore_button.setToolTip(self.tr("Восстановить полное окно чата агента"))
        self.restore_button.setAccessibleName(self.tr("Открыть полный чат агента"))
        self.transparency_button.setToolTip(self.tr("Прозрачный фон"))
        self.transparency_button.setAccessibleName(self.tr("Прозрачный фон компактного чата"))
        self.stop_button.setToolTip(self.tr("Остановить задачу агента"))
        self.stop_button.setAccessibleName(self.tr("Остановить задачу агента"))
        self.text_view.setAccessibleName(self.tr("Ответ агента"))
        if not self._text:
            self.text_view.setPlainText(self.tr("Ответ агента появится здесь"))
            self._format_text()

    def paintEvent(self, event) -> None:
        if self._transparent:
            return
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            background = self.palette().color(QPalette.ColorRole.Window)
            background.setAlpha(218)
            border = self.palette().color(QPalette.ColorRole.Mid)
            border.setAlpha(180)
            painter.setBrush(background)
            painter.setPen(border)
            painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 10, 10)

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        if event.type() == QEvent.Type.FontChange:
            self._update_text_minimum()
            self.updateGeometry()
        if event.type() == QEvent.Type.PaletteChange and hasattr(self, "text_view"):
            self._update_shadow_color()
        if event.type() == QEvent.Type.DevicePixelRatioChange and hasattr(self, "text_view"):
            self._update_transparency_icon()
        super().changeEvent(event)

    def closeEvent(self, event) -> None:
        self.closed.emit()
        super().closeEvent(event)
