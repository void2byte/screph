"""Plain-text, growing composer used by both Screph chat surfaces."""
from __future__ import annotations

import math

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QPainter, QPen, QPolygonF, QTextCursor, QTextOption
from PySide6.QtWidgets import QFrame, QPushButton, QSizePolicy, QStyle, QStyleOptionButton, QStylePainter, QTextEdit, QVBoxLayout


class ChatComposerFrame(QFrame):
    """Shared composer surface; owners supply their model and attachment controls."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("chatComposer", True)
        self.setStyleSheet('QFrame[chatComposer="true"] { border: 1px solid palette(mid); '
                           'border-radius: 14px; background: palette(base); }')
        self.content_layout = QVBoxLayout(self)
        self.content_layout.setContentsMargins(8, 6, 8, 8)
        self.content_layout.setSpacing(6)


class ChatSubmitButton(QPushButton):
    """One primary action: send while idle, interrupt while a turn is running."""
    send_requested = Signal()
    stop_requested = Signal()

    def __init__(self, parent=None, *, translate=None):
        super().__init__(parent)
        self._translate = translate or self.tr
        self.busy = False
        self._composer = None
        self._available = True
        self._has_attachment = False
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setStyleSheet("QPushButton { border: 2px solid transparent; border-radius: 14px; "
                           "padding: 4px; background: palette(text); color: palette(base); font-weight: 600; }"
                           "QPushButton:focus { border-color: palette(highlight); }"
                           "QPushButton:disabled { background: palette(mid); color: palette(base); }")
        self.clicked.connect(self._activate)
        self.set_busy(False)

    def bind_composer(self, composer):
        self._composer = composer
        composer.textChanged.connect(self._refresh_enabled)
        composer.submitted.connect(self._send_from_composer)
        self._refresh_enabled()

    def _send_from_composer(self):
        # Enter submits a draft; it must never turn into an accidental interrupt.
        if not self.busy:
            self.click()

    def set_available(self, available: bool):
        self._available = bool(available)
        self._refresh_enabled()

    def _refresh_enabled(self):
        has_text = self._composer is None or bool(self._composer.toPlainText().strip())
        self.setEnabled(self._available and (self.busy or has_text or self._has_attachment))

    def set_has_attachment(self, attached: bool):
        self._has_attachment = bool(attached)
        if self._composer is not None:
            self._composer.set_has_attachment(attached)
        self._refresh_enabled()

    def _activate(self):
        if self.busy:
            self.stop_requested.emit()
        else:
            self.send_requested.emit()

    def set_busy(self, busy: bool):
        self.busy = bool(busy)
        self.retranslate_ui()
        self._refresh_enabled()

    def sizeHint(self):
        metrics = self.fontMetrics()
        side = max(metrics.height(), metrics.horizontalAdvance("■"), metrics.horizontalAdvance("↑")) + 16
        return QSize(side, side)

    def minimumSizeHint(self):
        return self.sizeHint()

    def paintEvent(self, event):
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.text = ""
        with QStylePainter(self) as painter:
            painter.drawControl(QStyle.ControlElement.CE_PushButton, option)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            center = self.rect().center()
            half = self.fontMetrics().height() / 3
            color = self.palette().buttonText().color()
            if self.busy:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(color)
                painter.drawRoundedRect(QRectF(center.x() - half, center.y() - half, half * 2, half * 2), 1.5, 1.5)
            else:
                painter.setPen(QPen(color, 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                painter.drawLine(QPointF(center.x(), center.y() + half), QPointF(center.x(), center.y() - half))
                painter.drawPolyline(QPolygonF([
                    QPointF(center.x() - half, center.y()), QPointF(center.x(), center.y() - half),
                    QPointF(center.x() + half, center.y()),
                ]))

    def retranslate_ui(self):
        text = self._translate("Остановить" if self.busy else "Отправить")
        self.setText("■" if self.busy else "↑")
        self.setToolTip(text)
        self.setAccessibleName(text)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "busy"):
            self.retranslate_ui()


class ChatComposer(QTextEdit):
    submitted = Signal()
    files_dropped = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._submit_enabled = True
        self._file_drop_enabled = False
        self.setAcceptRichText(False)
        self.setAcceptDrops(True)
        self.setTabChangesFocus(True)
        self.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setStyleSheet("QTextEdit { border: none; padding: 6px; background: transparent; }")
        self.document().documentLayout().documentSizeChanged.connect(self._content_changed)
        self._update_limits()
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setAccessibleName(self.tr("Сообщение агенту"))
        self.setPlaceholderText(self.tr("Опишите задачу…"))
        self.setToolTip(self.tr("Enter — отправить · Shift+Enter — новая строка"))

    def show_draft(self, text: str):
        """Show another text with the cursor after it: typing and dictation go on from there."""
        self.setPlainText(text)
        self.moveCursor(QTextCursor.MoveOperation.End)

    def append_text(self, text: str):
        """Add a block to the draft as one undo step: setPlainText would erase the undo history."""
        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.beginEditBlock()
        cursor.insertText(text if self.document().isEmpty() else "\n\n" + text)
        cursor.endEditBlock()
        self.setTextCursor(cursor)
        self.ensureCursorVisible()

    def set_submit_enabled(self, enabled: bool):
        self._submit_enabled = bool(enabled)

    def set_has_attachment(self, attached: bool):
        self._has_attachment = bool(attached)

    def set_file_drop_enabled(self, enabled: bool):
        self._file_drop_enabled = bool(enabled)

    def _update_limits(self):
        line = self.fontMetrics().lineSpacing()
        self._min_height = line * 3 + 20
        self._max_height = line * 8 + 20
        self.setMinimumHeight(self._min_height)
        self.setMaximumHeight(self._max_height)
        self.updateGeometry()

    def _content_changed(self, *_args):
        self.updateGeometry()

    def sizeHint(self):
        hint = super().sizeHint()
        height = math.ceil(self.document().size().height()) + 18
        return QSize(hint.width(), max(self._min_height, min(self._max_height, height)))

    def minimumSizeHint(self):
        return QSize(self.fontMetrics().horizontalAdvance("Message to agent"), self._min_height)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if not event.modifiers() & (Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.ControlModifier):
                # An Enter still held from the window that filled this draft must not send it unread.
                if not event.isAutoRepeat() and self._submit_enabled and (self.toPlainText().strip() or getattr(self, "_has_attachment", False)):
                    self.submitted.emit()
                event.accept()
                return
        super().keyPressEvent(event)

    def insertFromMimeData(self, source):
        paths = [url.toLocalFile() for url in source.urls() if url.isLocalFile()]
        if paths and self._file_drop_enabled:
            self.files_dropped.emit(paths)
        elif source.hasText():
            self.insertPlainText(source.text())

    def canInsertFromMimeData(self, source):
        return source.hasText() or (self._file_drop_enabled and any(url.isLocalFile() for url in source.urls()))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        elif event.type() in (QEvent.Type.FontChange, QEvent.Type.ApplicationFontChange):
            self._update_limits()
