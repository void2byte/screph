"""The left column of an agent window: its dialogues in one list, the search over their messages."""
from __future__ import annotations

from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtWidgets import QLineEdit, QSplitter, QVBoxLayout, QWidget

from runtime.qt_jobs import QtJobController
from ui_common.agent_chat.controls import ChatIconButton
from ui_common.icons import themed_icon

from ..conversations.history import search_history
from ..conversations.roi_sessions import in_history
from .support_details import SupportDetails
from .workspace_records import _compact_session_row

FULL_WIDTH, LEAST_WIDTH = 240, 180


class _Search(QLineEdit):
    left = Signal()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.left.emit()
        else:
            super().keyPressEvent(event)


class AgentHistoryPanel(QWidget):
    """``add_list`` puts the list in; the owner of the history gives its rows with ``present``."""

    folded = Signal(bool)

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("agentHistoryPanel")
        self.list = None
        self._rows, self._matches, self._records, self._indexed = [], (), [], []
        self._source, self._current_id = None, ""
        self._expanded, self._expanded_width = True, FULL_WIDTH
        self._generation = 0
        self._job = QtJobController(self)
        self._job.finished.connect(self._finished)
        self._delay = QTimer(self)
        self._delay.setSingleShot(True)
        self._delay.setInterval(250)
        self._delay.timeout.connect(self._start_search)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(6)
        self.toggle_button = ChatIconButton("panel_left", self)
        self.toggle_button.setObjectName("agentHistoryToggle")
        self.toggle_button.clicked.connect(self._toggle)
        self.search_button = ChatIconButton("magnifier", self)
        self.search_button.setObjectName("agentHistorySearchButton")
        self.search_button.setCheckable(True)
        self.search_button.toggled.connect(self._show_search)
        self.search = _Search(self)
        self.search.setObjectName("agentHistorySearch")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(themed_icon("magnifier", "muted"), QLineEdit.ActionPosition.LeadingPosition)
        self.search.setStyleSheet(
            "QLineEdit { border: 1px solid transparent; border-radius: 7px; "
            "padding: 5px 6px; background: palette(base); }"
            "QLineEdit:focus { border-color: palette(highlight); }")
        self.search.textChanged.connect(self._query_changed)
        self.search.returnPressed.connect(self._start_search)
        self.search.left.connect(lambda: self.search_button.setChecked(False))
        self.search.hide()
        self.support = SupportDetails(self)
        self.support.asked.connect(self._scope_changed)
        self._sync_width_limits()
        self.retranslate_ui()

    def add_list(self, dialogues):
        """``AgentList``. The column folds with it, so the buttons of the column stand in its header."""
        self.list = dialogues
        dialogues.header.insertWidget(0, self.toggle_button)
        dialogues.header.insertWidget(dialogues.header.indexOf(dialogues.menu_button), self.search_button)
        dialogues.layout().insertWidget(1, self.search)
        self.layout().addWidget(dialogues, 1)
        self._render()

    def present(self, rows, current_id, indexed, root, scope):
        source = (root, scope)
        changed = source != self._source or indexed != self._indexed
        self._rows, self._current_id = list(rows), str(current_id or "")
        self._indexed, self._source = indexed, source
        if changed and self.search.text().strip():
            self._query_changed()
        else:
            self._render()

    def set_busy(self, busy):
        if self.list is not None:
            self.list.set_busy(busy)

    # -- the rows

    def _filtered_rows(self):
        query = self.search.text().casefold().strip()
        seen = set()
        for row in (*self._rows, *self._matches):
            words = " ".join((row["agent"], row["title"], row["subtitle"], row["changed"][:10])).casefold()
            if row["id"] not in seen and ("excerpt" in row or query in words):
                seen.add(row["id"])
                yield row

    def _render(self):
        if self.list is not None:
            query, rows = self.search.text().strip(), list(self._filtered_rows())
            self.list.show_history(rows, found=bool(query))
            self.list.say(self.tr("Ищем в сообщениях…") if self._delay.isActive() or self._job.is_running else
                          self.tr("Нет совпадений.") if query and not rows else "")
        self._show_details()

    def _show_search(self, shown):
        self.search.setVisible(shown)
        if shown:
            self.search.setFocus()
        else:
            self.search.clear()

    def cancel_search(self):
        self._generation += 1
        self._delay.stop()
        self._job.cancel()

    def _query_changed(self):
        self.cancel_search()
        self._matches, self._records = (), []
        if self.search.text().strip() and self._source:
            self._delay.start()
        self._render()

    def _start_search(self):
        self._delay.stop()
        query = self.search.text().strip()
        if not query or not self._source:
            return
        if self._job.is_running:
            self._delay.start()
            return
        root, scope = self._source
        indexed = self._indexed
        all_projects = self.support.isVisible() and self.support.all_projects.isChecked()
        self._job.start(
            "agent.history.search",
            lambda _request, token: search_history(root, scope, indexed, query, all_projects=all_projects, token=token),
            context_revision=str(self._generation),
        )

    def _finished(self, result):
        if result.request.context_revision != str(self._generation):
            return
        if result.ok:
            self._matches, self._records = result.value
            self._render()
        elif self.list is not None:
            self.list.say(self.tr("Не удалось выполнить поиск по сообщениям."))

    # -- the records for support

    def _scope_changed(self):
        if self.support.all_projects.isChecked() and self.search.text().strip():
            self._query_changed()
        else:
            self._show_details()

    def _show_details(self):
        if not self.support.isVisible() or self._source is None:
            return
        scope = self._source[1]
        if self.search.text().strip():
            hits = {row["session_id"]: row for row in self._records}
            shown = {row["id"] for row in self._filtered_rows()}
            records = [hits.get(row["session_id"], row) for row in self._indexed
                       if row["session_id"] in hits or row["session_id"] in shown]
        else:
            records = [row for row in self._indexed
                       if self.support.all_projects.isChecked() or in_history(scope, row.get("metadata", {}))]
        # Keep the open conversation first. A diagnostic row never opens another project's dialogue.
        ordered = sorted(records, key=lambda row: row["session_id"] != self._current_id)
        self.support.write("\n\n".join(_compact_session_row(row) for row in ordered[:100]))

    # -- the column

    def is_folded(self):
        return not self._expanded

    def fold(self, folded):
        if folded != self.is_folded():
            self._toggle()

    def _toggle(self):
        splitter = self.parentWidget()
        sizes = splitter.sizes() if isinstance(splitter, QSplitter) else None
        if self._expanded:
            self._expanded_width = max(LEAST_WIDTH, self.width())
        self._expanded = not self._expanded
        self.search_button.setVisible(self._expanded)
        self.search.setVisible(self._expanded and self.search_button.isChecked())
        if self.list is not None:
            self.list.set_folded(not self._expanded)
        self._sync_width_limits()
        self._translate_toggle()
        if sizes is not None:
            sizes[splitter.indexOf(self)] = self._expanded_width if self._expanded else self.maximumWidth()
            splitter.setSizes(sizes)
        self.folded.emit(not self._expanded)

    def _sync_width_limits(self):
        collapsed_width = self.toggle_button.sizeHint().width() + 8
        self.setMinimumWidth(LEAST_WIDTH if self._expanded else collapsed_width)
        self.setMaximumWidth(16777215 if self._expanded else collapsed_width)

    def _translate_toggle(self):
        self.toggle_button.set_label(
            self.tr("Скрыть список диалогов") if self._expanded else self.tr("Показать список диалогов"))

    def retranslate_ui(self):
        self._translate_toggle()
        self.search_button.set_label(self.tr("Поиск по диалогам и сообщениям"))
        self.search.setPlaceholderText(self.tr("Поиск"))
        self.search.setAccessibleName(self.tr("Поиск по диалогам и сообщениям"))
        self._render()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        elif event.type() == QEvent.Type.FontChange:
            self._sync_width_limits()
