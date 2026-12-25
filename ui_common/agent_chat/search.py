"""Find within the displayed transcript, without changing its source messages."""
from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QPalette, QTextCursor
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QTextEdit, QWidget

from .controls import ChatIconButton


class TranscriptSearchBar(QWidget):
    close_requested = Signal()
    navigated = Signal()

    def __init__(self, view):
        super().__init__(view)
        self.view = view
        self._matches = []
        self._current = -1
        self.setObjectName("chatTranscriptSearch")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 4)
        row.setSpacing(4)
        row.setProperty("screph_keep_spread_row", True)
        self.query = QLineEdit(self)
        self.query.setObjectName("chatTranscriptSearchQuery")
        self.query.setClearButtonEnabled(True)
        self.query.setStyleSheet(
            "QLineEdit { border: 1px solid palette(mid); border-radius: 7px; padding: 5px 8px; }"
            "QLineEdit:focus { border-color: palette(highlight); }"
        )
        self.counter = QLabel(self)
        self.counter.setStyleSheet("color: palette(window-text);")
        self.previous_button = ChatIconButton("up", self)
        self.previous_button.setObjectName("chatSearchPrevious")
        self.next_button = ChatIconButton("down", self)
        self.next_button.setObjectName("chatSearchNext")
        self.close_button = ChatIconButton("close", self)
        self.close_button.setObjectName("chatSearchClose")
        row.addWidget(self.query, 1)
        for widget in (self.counter, self.previous_button, self.next_button, self.close_button):
            row.addWidget(widget)
            widget.installEventFilter(self)
        self.query.installEventFilter(self)
        self.query.textChanged.connect(lambda: self.refresh(reset=True))
        self.previous_button.clicked.connect(lambda: self._navigate(-1))
        self.next_button.clicked.connect(lambda: self._navigate(1))
        self.close_button.clicked.connect(self.close_requested)
        self.retranslate_ui()
        self.hide()

    def retranslate_ui(self):
        self.query.setPlaceholderText(self.tr("Найти в диалоге"))
        self.query.setAccessibleName(self.tr("Поиск в диалоге"))
        self.query.setToolTip(self.tr("Поиск по отображаемому тексту. Enter — дальше, Shift+Enter — назад."))
        self.previous_button.set_label(self.tr("Предыдущее совпадение"))
        self.next_button.set_label(self.tr("Следующее совпадение"))
        self.close_button.set_label(self.tr("Закрыть поиск (Esc)"))
        self._update_counter()

    def refresh(self, *, reset=False):
        if self.isHidden() and not self._matches:
            return
        previous = self._matches[self._current] if self._current >= 0 else None
        self._matches = []
        query = self.query.text()
        if query and not self.isHidden():
            cursor = QTextCursor(self.view.document())
            while True:
                cursor = self.view.document().find(query, cursor)
                if cursor.isNull():
                    break
                self._matches.append((cursor.selectionStart(), cursor.selectionEnd()))
        self._current = (self._matches.index(previous) if previous in self._matches
                         else 0 if self._matches else -1)
        self._highlight()
        self._update_counter()
        if reset and self._matches:
            self._reveal_current()

    def _cursor(self, span):
        cursor = QTextCursor(self.view.document())
        cursor.setPosition(span[0])
        cursor.setPosition(span[1], QTextCursor.MoveMode.KeepAnchor)
        return cursor

    def _highlight(self):
        selections = []
        color = self.view.palette().color(QPalette.ColorRole.Highlight)
        color.setAlpha(55)
        for span in self._matches:
            selection = QTextEdit.ExtraSelection()
            selection.cursor = self._cursor(span)
            selection.format.setBackground(color)
            selections.append(selection)
        self.view.setExtraSelections(selections)

    def _update_counter(self):
        count = len(self._matches)
        self.counter.setText(f"{self._current + 1}/{count}" if self.query.text() else "")
        self.counter.setAccessibleName(self.tr("Совпадение {current} из {total}").format(
            current=self._current + 1, total=count))
        self.previous_button.setEnabled(bool(count))
        self.next_button.setEnabled(bool(count))

    def _navigate(self, direction):
        if not self._matches:
            return
        self._current = (self._current + direction) % len(self._matches)
        self._update_counter()
        self._reveal_current()

    def _reveal_current(self):
        self.view.setTextCursor(self._cursor(self._matches[self._current]))
        self.view.ensureCursorVisible()
        self.navigated.emit()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                self.close_requested.emit()
                return True
            if watched is self.query and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._navigate(-1 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1)
                return True
        return super().eventFilter(watched, event)
