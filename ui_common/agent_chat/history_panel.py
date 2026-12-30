"""Shared chat navigation presentation; callers own history and native bindings."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout, QWidget

from .controls import ChatIconButton
from ui_common.icons import themed_icon


class ChatHistoryPanel(QWidget):
    conversation_selected = Signal(str)
    new_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("chatHistoryPanel")
        self._rows = []
        self._current_id = ""
        self._busy = False
        self._allow_navigation = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(6)
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(4)
        header.setProperty("screph_keep_spread_row", True)
        self.title_label = QLabel(self)
        self.title_label.setStyleSheet("color: palette(window-text);")
        header.addWidget(self.title_label, 1)
        self.new_button = ChatIconButton("new_chat", self)
        self.new_button.setObjectName("chatHistoryNew")
        self.new_button.clicked.connect(self.new_requested)
        header.addWidget(self.new_button)
        self.search = QLineEdit(self)
        self.search.setObjectName("chatHistorySearch")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(themed_icon("magnifier", "muted"), QLineEdit.ActionPosition.LeadingPosition)
        self.search.setStyleSheet(
            "QLineEdit { border: 1px solid transparent; border-radius: 7px; "
            "padding: 5px 6px; background: palette(base); }"
            "QLineEdit:focus { border-color: palette(highlight); }"
        )
        self.search.textChanged.connect(self._render_filtered)
        self.entries = QListWidget(self)
        self.entries.setObjectName("chatHistoryEntries")
        self.entries.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.entries.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.entries.setSpacing(3)
        self.entries.setStyleSheet(
            "QListWidget { border: none; background: transparent; outline: 0; }"
            "QListWidget::item { border: 1px solid transparent; border-radius: 7px; padding: 8px; }"
            "QListWidget::item:hover { background: palette(alternate-base); }"
            "QListWidget::item:selected { background: palette(base); color: palette(text); border-color: palette(mid); }"
            "QListWidget::item:focus { border-color: palette(highlight); }"
        )
        # Opening a dialogue rebuilds the list. Inside the click the next receiver would get a deleted row.
        self._chosen_id = ""
        self._chosen = QTimer(self)
        self._chosen.setSingleShot(True)
        self._chosen.setInterval(0)
        self._chosen.timeout.connect(lambda: self.conversation_selected.emit(self._chosen_id))
        self.entries.itemClicked.connect(self._select)
        self.entries.itemActivated.connect(self._select)
        self.status = QLabel(self)
        self.status.setObjectName("chatHistoryStatus")
        self.status.setWordWrap(True)
        layout.addWidget(self.search)
        layout.addLayout(header)
        layout.addWidget(self.entries, 1)
        layout.addWidget(self.status)
        layout.addStretch()
        self.retranslate_ui()

    def render(self, rows, current_id):
        rows, current_id = [dict(row) for row in rows], str(current_id or "")
        rebuild = rows != self._rows or current_id != self._current_id
        self._rows, self._current_id = rows, current_id
        if rebuild:
            self._render_filtered()
            return
        # Every message renders the list. The click that was refused still has to give the selection back.
        current = next((index for index in range(self.entries.count())
                        if self.entries.item(index).data(Qt.ItemDataRole.UserRole) == current_id), -1)
        if self.entries.currentRow() != current:
            with QSignalBlocker(self.entries):
                self.entries.clearSelection()
                self.entries.setCurrentRow(current)

    def _filtered_rows(self):
        query = self.search.text().casefold().strip()
        for row in self._rows:
            title = row.get("title") or self.tr("Новый диалог")
            label = " ".join((title, row.get("subtitle") or "", row.get("date") or ""))
            if not query or query in label.casefold():
                yield row

    def _render_filtered(self, *_):
        with QSignalBlocker(self.entries):
            self.entries.clear()
            for row in self._filtered_rows():
                title = str(row.get("title") or self.tr("Новый диалог"))
                subtitle = str(row.get("subtitle") or "")
                date = str(row.get("date") or "")
                detail = " · ".join(part for part in (subtitle, date) if part)
                item = QListWidgetItem("\n".join(filter(None, (title, detail))))
                item.setData(Qt.ItemDataRole.UserRole, str(row["id"]))
                item.setToolTip(item.text())
                self.entries.addItem(item)
                if str(row["id"]) == self._current_id:
                    self.entries.setCurrentItem(item)
            self.entries.setEnabled(not self._busy or self._allow_navigation)
        self.entries.setVisible(bool(self.entries.count()))
        self.status.setText(
            self.tr("Диалоги не найдены.") if not self._rows else
            self.tr("Нет совпадений.") if not self.entries.count() else ""
        )
        self.status.setVisible(bool(self.status.text()))

    def _select(self, item):
        session_id = str(item.data(Qt.ItemDataRole.UserRole))
        if (not self._busy or self._allow_navigation) and session_id != self._current_id:
            self._chosen_id = session_id
            self._chosen.start()

    def set_busy(self, busy, *, allow_navigation=False):
        self._busy = bool(busy)
        self._allow_navigation = bool(allow_navigation)
        self.new_button.setEnabled(not busy)
        self.entries.setEnabled(not busy or self._allow_navigation)

    def retranslate_ui(self):
        self.title_label.setText(self.tr("История"))
        self.new_button.set_label(self.tr("Новый диалог"))
        self.search.setPlaceholderText(self.tr("Поиск диалогов"))
        self.search.setAccessibleName(self.tr("Поиск диалогов"))
        self.entries.setAccessibleName(self.tr("История диалогов"))
        self._render_filtered()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
