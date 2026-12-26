"""Shared chat navigation presentation; callers own history and native bindings."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QSplitter, QToolButton, QVBoxLayout, QWidget,
)

from .controls import ChatIconButton
from ui_common.icons import themed_icon


class ChatHistoryPanel(QWidget):
    conversation_selected = Signal(str)
    new_requested = Signal()
    folded = Signal(bool)

    def __init__(self, parent=None, *, collapsible=True):
        super().__init__(parent)
        self.setObjectName("chatHistoryPanel")
        self._rows = []
        self._current_id = ""
        self._busy = False
        self._allow_navigation = False
        self._expanded = True
        self._expanded_width = 240
        self._companion = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(6)
        header = self.header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(4)
        header.setProperty("screph_keep_spread_row", True)
        self.toggle_button = ChatIconButton("panel_left", self)
        self.toggle_button.setObjectName("chatHistoryToggle")
        self.toggle_button.clicked.connect(self._toggle)
        header.addWidget(self.toggle_button)
        self.toggle_button.setVisible(collapsible)
        self.title_label = QLabel(self)
        self.title_label.setStyleSheet("color: palette(window-text);")
        header.addWidget(self.title_label, 1)
        self.new_button = ChatIconButton("new_chat", self)
        self.new_button.setObjectName("chatHistoryNew")
        self.new_button.clicked.connect(self.new_requested)
        header.addWidget(self.new_button)
        layout.addLayout(header)
        self.body = QWidget(self)
        body_layout = QVBoxLayout(self.body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(6)
        self.search = QLineEdit(self.body)
        self.search.setObjectName("chatHistorySearch")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(themed_icon("magnifier", "muted"), QLineEdit.ActionPosition.LeadingPosition)
        self.search.setStyleSheet(
            "QLineEdit { border: 1px solid transparent; border-radius: 7px; "
            "padding: 5px 6px; background: palette(base); }"
            "QLineEdit:focus { border-color: palette(highlight); }"
        )
        self.search.textChanged.connect(self._query_changed)
        self.entries = QListWidget(self.body)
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
        self.image_group = QToolButton(self.body)
        self.image_group.setObjectName("chatHistoryImageProcessingToggle")
        self.image_group.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.image_group.setCheckable(True)
        self.image_group.setChecked(False)
        self.image_group.toggled.connect(self._toggle_image_group)
        self.image_entries = QListWidget(self.body)
        self.image_entries.setObjectName("chatHistoryImageProcessingEntries")
        self.image_entries.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.image_entries.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.image_entries.setSpacing(self.entries.spacing())
        self.image_entries.setStyleSheet(self.entries.styleSheet())
        self.image_entries.itemClicked.connect(self._select)
        self.image_entries.itemActivated.connect(self._select)
        self.image_entries.hide()
        self.status = QLabel(self.body)
        self.status.setObjectName("chatHistoryStatus")
        self.status.setWordWrap(True)
        if collapsible:
            body_layout.addWidget(self.search)
        else:
            layout.insertWidget(0, self.search)
        body_layout.addWidget(self.entries, 1)
        body_layout.addWidget(self.image_group)
        body_layout.addWidget(self.image_entries, 1)
        body_layout.addWidget(self.status)
        layout.addWidget(self.body, 1)
        layout.addStretch()
        self.setMinimumWidth(180)
        self.retranslate_ui()

    def add_companion(self, companion):
        """Another list over the history. The column folds with it, so the fold button moves to its ``header``."""
        self._companion = companion
        companion.header.insertWidget(0, self.toggle_button)
        self.layout().insertWidget(0, companion)
        self.layout().addWidget(companion.footer)
        self._translate_toggle()

    def render(self, rows, current_id):
        rows, current_id = [dict(row) for row in rows], str(current_id or "")
        rebuild = rows != self._rows or current_id != self._current_id
        self._rows, self._current_id = rows, current_id
        if rebuild:
            self._render_filtered()
            return
        # With an archive the list has hundreds of rows, and every message renders it. The click that
        # was refused still has to give the selection back.
        for entries in (self.entries, self.image_entries):
            current = next((index for index in range(entries.count())
                            if entries.item(index).data(Qt.ItemDataRole.UserRole) == current_id), -1)
            if entries.currentRow() != current:
                with QSignalBlocker(entries):
                    entries.clearSelection()
                    entries.setCurrentRow(current)

    def _query_changed(self):
        self._render_filtered()

    def _filtered_rows(self):
        query = self.search.text().casefold().strip()
        for row in self._rows:
            title = row.get("title") or self.tr("Новый диалог")
            label = " ".join((title, row.get("subtitle") or "", row.get("date") or ""))
            if not query or query in label.casefold():
                yield row

    def _render_filtered(self, *_):
        with QSignalBlocker(self.entries), QSignalBlocker(self.image_entries):
            self.entries.clear()
            self.image_entries.clear()
            for row in self._filtered_rows():
                title = str(row.get("title") or self.tr("Новый диалог"))
                subtitle = str(row.get("subtitle") or "")
                date = str(row.get("date") or "")
                detail = " · ".join(part for part in (subtitle, date) if part)
                item = QListWidgetItem("\n".join(filter(None, (title, detail, row.get("excerpt")))))
                item.setData(Qt.ItemDataRole.UserRole, str(row["id"]))
                item.setToolTip(item.text())
                entries = (self.image_entries if row.get("category") == "image_processing"
                           else self.entries)
                entries.addItem(item)
                if str(row["id"]) == self._current_id:
                    entries.setCurrentItem(item)
            self.entries.setEnabled(not self._busy or self._allow_navigation)
            self.image_entries.setEnabled(not self._busy or self._allow_navigation)
        self.image_group.setVisible(bool(self.image_entries.count()))
        self.entries.setVisible(bool(self.entries.count()))
        self._toggle_image_group(self.image_group.isChecked())
        self.image_group.setText(self.tr("Обработка изображений ({count})").format(
            count=self.image_entries.count()))
        font = self.image_group.font()
        font.setBold(any(str(row["id"]) == self._current_id and
                         row.get("category") == "image_processing" for row in self._rows))
        self.image_group.setFont(font)
        self.status.setText(
            self.tr("Диалоги не найдены.") if not self._rows else
            self.tr("Нет совпадений.") if not (self.entries.count() or self.image_entries.count()) else ""
        )
        self.status.setVisible(bool(self.status.text()))

    def _toggle_image_group(self, expanded):
        self.image_group.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self.image_entries.setVisible(bool(expanded and self.image_entries.count()))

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
        self.image_entries.setEnabled(not busy or self._allow_navigation)

    def is_folded(self):
        return not self._expanded

    def fold(self, folded):
        if folded != self.is_folded():
            self._toggle()

    def _toggle(self):
        splitter = self.parentWidget()
        sizes = splitter.sizes() if isinstance(splitter, QSplitter) else None
        if self._expanded:
            self._expanded_width = max(180, self.width())
        self._expanded = not self._expanded
        self.body.setVisible(self._expanded)
        self.title_label.setVisible(self._expanded)
        self.new_button.setVisible(self._expanded)
        if self._companion is not None:
            self._companion.set_folded(not self._expanded)
        self._sync_width_limits()
        self._translate_toggle()
        if sizes is not None:
            sizes[splitter.indexOf(self)] = self._expanded_width if self._expanded else self.maximumWidth()
            splitter.setSizes(sizes)
        self.folded.emit(not self._expanded)

    def _sync_width_limits(self):
        collapsed_width = self.toggle_button.sizeHint().width() + 8
        self.setMinimumWidth(180 if self._expanded else collapsed_width)
        self.setMaximumWidth(16777215 if self._expanded else collapsed_width)

    def _translate_toggle(self):
        if self._companion is not None:
            label = self.tr("Скрыть агентов и историю") if self._expanded else self.tr("Показать агентов и историю")
        else:
            label = self.tr("Скрыть историю") if self._expanded else self.tr("Показать историю")
        self.toggle_button.set_label(label)

    def retranslate_ui(self):
        self._translate_toggle()
        self.title_label.setText(self.tr("История"))
        self.new_button.set_label(self.tr("Новый диалог"))
        self.search.setPlaceholderText(self.tr("Поиск диалогов"))
        self.search.setAccessibleName(self.tr("Поиск диалогов"))
        self.entries.setAccessibleName(self.tr("История диалогов"))
        self.image_group.setAccessibleName(self.tr("Обработка изображений"))
        self.image_entries.setAccessibleName(self.tr("История обработки изображений"))
        self._render_filtered()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        elif event.type() == QEvent.Type.FontChange:
            self._sync_width_limits()
