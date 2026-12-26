"""The agent's History. Text search and optional diagnostics share the same query and archive filter."""
from __future__ import annotations

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import QCheckBox, QPlainTextEdit, QToolButton

from runtime.qt_jobs import QtJobController
from ui_common.agent_chat.history_panel import ChatHistoryPanel

from ..conversations.history import search_history
from ..conversations.roi_sessions import in_history
from .workspace_records import _compact_session_row


class AgentHistoryPanel(ChatHistoryPanel):
    def __init__(self, parent):
        self._matches = ()
        self._only_archived = False
        super().__init__(parent)
        self._source = None
        self._indexed = []
        self._records = []
        self._generation = 0
        self._job = QtJobController(self)
        self._job.finished.connect(self._finished)
        self._delay = QTimer(self)
        self._delay.setSingleShot(True)
        self._delay.setInterval(250)
        self._delay.timeout.connect(self._start_search)

        self.archive_button = QToolButton(self)
        self.archive_button.setObjectName("chatHistoryArchive")
        self.archive_button.setCheckable(True)
        self.archive_button.setAutoRaise(True)
        self.header.insertWidget(self.header.indexOf(self.new_button), self.archive_button)
        self.folded.connect(self.archive_button.setHidden)
        self.archive_button.toggled.connect(self._filter_archive)

        self.details_button = QToolButton(self.body)
        self.details_button.setObjectName("chatHistoryDetails")
        self.details_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.details_button.setAutoRaise(True)
        self.details_button.setCheckable(True)
        self.details_button.setArrowType(Qt.ArrowType.RightArrow)
        self.all_projects = QCheckBox(self.body)
        self.details = QPlainTextEdit(self.body)
        self.details.setObjectName("chatHistoryRecords")
        self.details.setReadOnly(True)
        self.details.setMaximumHeight(160)
        for widget in (self.details_button, self.all_projects, self.details):
            self.body.layout().addWidget(widget)
        self.details.hide()
        self.all_projects.hide()
        self.details_button.toggled.connect(self._toggle_details)
        self.all_projects.toggled.connect(self._query_changed)
        self.search.returnPressed.connect(self._start_search)
        self._translate_history()

    def present(self, rows, current_id, indexed, root, scope):
        source = (root, scope)
        changed = source != self._source or indexed != self._indexed
        self._indexed, self._source = indexed, source
        self.render(rows, current_id)
        if changed and self.search.text().strip():
            self._query_changed()
        else:
            self._show_details()

    def _filtered_rows(self):
        seen = set()
        for rows in (super()._filtered_rows(), self._matches):
            for row in rows:
                if row["id"] in seen or (self._only_archived and not row.get("archived")):
                    continue
                seen.add(row["id"])
                yield row

    def _filter_archive(self, checked):
        self._only_archived = checked
        self._query_changed()

    def _toggle_details(self, checked):
        self.details_button.setArrowType(Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow)
        self.all_projects.setVisible(checked)
        self.details.setVisible(checked)
        if self.all_projects.isChecked() and self.search.text().strip():
            self._query_changed()
        else:
            self._show_details()

    def cancel_search(self):
        self._generation += 1
        self._delay.stop()
        self._job.cancel()

    def _query_changed(self):
        self.cancel_search()
        self._matches, self._records = (), []
        self._render_filtered()
        self._show_details()
        if self.search.text().strip() and self._source:
            self.status.setText(self.tr("Ищем в сообщениях…"))
            self.status.show()
            self._delay.start()

    def _start_search(self):
        self._delay.stop()
        query = self.search.text().strip()
        if not query or not self._source:
            return
        if self._job.is_running:
            self._delay.start()
            return
        root, scope = self._source
        indexed, archived = self._indexed, self._only_archived
        all_projects = self.details_button.isChecked() and self.all_projects.isChecked()
        self._job.start(
            "agent.history.search",
            lambda _request, token: search_history(root, scope, indexed, query, archive_only=archived,
                                                    all_projects=all_projects, token=token),
            context_revision=str(self._generation),
        )

    def _finished(self, result):
        if result.request.context_revision != str(self._generation):
            return
        if not result.ok:
            self.status.setText(self.tr("Не удалось выполнить поиск по сообщениям."))
            self.status.show()
            return
        self._matches, self._records = result.value
        self._render_filtered()
        self._show_details()

    def _show_details(self):
        if not self.details_button.isChecked() or self._source is None:
            return
        scope = self._source[1]
        if self.search.text().strip():
            hits = {row["session_id"]: row for row in self._records}
            shown = {row["id"] for row in self._filtered_rows()}
            records = [hits.get(row["session_id"], row) for row in self._indexed
                       if row["session_id"] in hits or row["session_id"] in shown]
        else:
            records = [row for row in self._indexed
                       if (not self._only_archived or row.get("archived"))
                       and (self.all_projects.isChecked() or in_history(scope, row.get("metadata", {})))]
        # Keep the open conversation first. A diagnostic row never opens another project's dialogue.
        ordered = sorted(records, key=lambda row: row["session_id"] != self._current_id)
        text = "\n\n".join(_compact_session_row(row) for row in ordered[:100])
        if self.details.toPlainText() != text:
            self.details.setPlainText(text)

    def retranslate_ui(self):
        super().retranslate_ui()
        self.search.setPlaceholderText(self.tr("Поиск по истории"))
        self.search.setAccessibleName(self.tr("Поиск по диалогам и сообщениям"))

    def _translate_history(self):
        self.archive_button.setText(self.tr("Архив"))
        self.archive_button.setToolTip(self.tr("Показать только диалоги в архиве"))
        self.details_button.setText(self.tr("Технические сведения"))
        self.details.setAccessibleName(self.details_button.text())
        self.details.setPlaceholderText(self.tr("Нет записей."))
        self.all_projects.setText(self.tr("Все проекты"))
        self.all_projects.setToolTip(self.tr("Показать технические сведения по всем проектам без переключения чата."))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self._translate_history()
