from __future__ import annotations

from typing import Any

from PySide6.QtCore import QCoreApplication, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
    QApplication,
)

from ..agent_ide import (
    AgentIdeActionRequestStore,
    AgentIdeActionResolution,
)
from ..session_runtime import ensure_current_process_codegen_session


class AgentIdeActionRequestsPanel(QWidget):
    """Visible user boundary for pending agent-to-Screph requests."""

    request_resolved = Signal(object)
    attention_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._session = ensure_current_process_codegen_session()
        self._store = AgentIdeActionRequestStore(self._session.action_requests_dir)
        self._records_by_id: dict[str, Any] = {}
        self._notified_requests = set()
        self._setup_ui()
        self._timer = QTimer(self)
        self._timer.setInterval(1_000)
        self._timer.timeout.connect(self.refresh)
        self.refresh()  # The window is not shown yet: waiting requests are announced by the timer.
        self._timer.start()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        self.summary_label = QLabel(self)
        self.summary_label.setWordWrap(True)
        layout.addWidget(self.summary_label)

        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.setChildrenCollapsible(False)
        self.requests_list = QListWidget(splitter)
        self.requests_list.setMinimumWidth(260)
        self.requests_list.currentItemChanged.connect(self._show_selected)
        splitter.addWidget(self.requests_list)

        details_host = QWidget(splitter)
        details_layout = QVBoxLayout(details_host)
        details_layout.setContentsMargins(0, 0, 0, 0)
        details_layout.setSpacing(8)

        self.details_view = QPlainTextEdit(details_host)
        self.details_view.setReadOnly(True)
        details_layout.addWidget(self.details_view, 1)

        self.response_input = QPlainTextEdit(details_host)
        from ui_common.editor_text_port import QtTextDocumentPort
        self.agent_response_document = QtTextDocumentPort(
            self.response_input, title=self.tr("Черновик ответа агенту")
        )
        self.response_input.setMinimumHeight(88)
        self.response_input.setMaximumHeight(160)
        details_layout.addWidget(self.response_input)

        actions = QHBoxLayout()
        self.resolve_btn = QPushButton(details_host)
        self.resolve_btn.clicked.connect(self._resolve_selected)
        actions.addWidget(self.resolve_btn)
        self.reject_btn = QPushButton(details_host)
        self.reject_btn.clicked.connect(self._reject_selected)
        actions.addWidget(self.reject_btn)
        self.refresh_btn = QPushButton(details_host)
        self.refresh_btn.clicked.connect(self.refresh)
        actions.addWidget(self.refresh_btn)
        actions.addStretch(1)
        details_layout.addLayout(actions)

        splitter.addWidget(details_host)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([320, 900])
        layout.addWidget(splitter, 1)
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self.summary_label.setText(
            QCoreApplication.translate(
                "AgentIdeActionRequestsPanel",
                "Запросы от кодового агента не выполняются автоматически. Действия Screph "
                "проходят через предпросмотр агента и подтверждение.",
            )
        )
        self.response_input.setPlaceholderText(
            QCoreApplication.translate(
                "AgentIdeActionRequestsPanel",
                "Ответ пользователю/агенту или пояснение решения…",
            )
        )
        self.resolve_btn.setText(
            QCoreApplication.translate("AgentIdeActionRequestsPanel", "Ответить")
        )
        self.reject_btn.setText(
            QCoreApplication.translate("AgentIdeActionRequestsPanel", "Отклонить")
        )
        self.refresh_btn.setText(
            QCoreApplication.translate("AgentIdeActionRequestsPanel", "Обновить")
        )

    def _selected_request_id(self) -> str:
        item = self.requests_list.currentItem()
        if item is None:
            return ""
        return str(item.data(Qt.ItemDataRole.UserRole) or "").strip()

    @property
    def question(self) -> str:
        """The request that waits for the person's answer, "" when there is none."""
        return next((record.request.title for record in self._records_by_id.values()
                     if record.request.target == "user"), "")

    def refresh(self) -> None:
        selected_id = self._selected_request_id()
        records = self._store.list_records(
            statuses=("pending",),
            session_id=self._session.session_id,
        )
        records = [record for record in records if record.request.target != "feedback"]
        self._records_by_id = {
            record.request.request_id: record for record in records
        }
        self.requests_list.blockSignals(True)
        try:
            self.requests_list.clear()
            selected_row = -1
            for row, record in enumerate(records):
                request = record.request
                action_suffix = f" · {request.action_kind}" if request.action_kind else ""
                item = QListWidgetItem(
                    f"[{request.target}] {request.title}{action_suffix}"
                )
                item.setData(Qt.ItemDataRole.UserRole, request.request_id)
                self.requests_list.addItem(item)
                if request.request_id == selected_id:
                    selected_row = row
            if selected_row < 0 and records:
                selected_row = 0
            if selected_row >= 0:
                self.requests_list.setCurrentRow(selected_row)
        finally:
            self.requests_list.blockSignals(False)
        self._show_selected(self.requests_list.currentItem(), None)
        pending = [record.request.request_id for record in records if record.request.target == "user"
                   and record.request.request_id not in self._notified_requests]
        if pending and self._timer.isActive():
            self._notified_requests.update(pending)
            from ui_common import notifications
            # One by one: two hidden windows that look at different moments see different sets of requests.
            if all([notifications.announce_away(
                    self, self.tr("Агент ждёт ответа"), key=identity,
                    waiting=lambda identity=identity: identity in self._records_by_id,
                    present=self.attention_requested.emit) for identity in pending]):
                return
            QApplication.beep()
            notifications.information(self, self.tr("Агент ждёт ответа"), self.tr(
                "Откройте панель запросов, прочитайте предложение и подтвердите или отклоните его."))

    def _show_selected(self, current, _previous) -> None:
        request_id = (
            str(current.data(Qt.ItemDataRole.UserRole) or "").strip()
            if current is not None
            else ""
        )
        record = self._records_by_id.get(request_id)
        enabled = record is not None
        user_response = enabled and record.request.target == "user"
        self.resolve_btn.setEnabled(user_response)
        self.response_input.setEnabled(user_response)
        self.reject_btn.setEnabled(enabled)
        if record is None:
            self.details_view.setPlainText(
                QCoreApplication.translate(
                    "AgentIdeActionRequestsPanel",
                    "Нет ожидающих запросов.",
                )
            )
            return
        request = record.request
        if request.target == "user":
            route_note = QCoreApplication.translate(
                "CodeIntegrationMessages",
                "Ожидается ответ пользователя в этой панели.",
            )
        else:
            route_note = (
                QCoreApplication.translate(
                    "CodeIntegrationMessages",
                    "Запрос передан агенту Screph; здесь его можно только отклонить. "
                    "Действие будет завершено через политику подтверждения агента.",
                )
            )
        lines = [
            f"ID: {request.request_id}",
            f"Target: {request.target}",
            f"Kind: {request.kind}",
        ]
        if request.action_kind:
            lines.append(f"Screph action: {request.action_kind}")
        lines.extend(
            [
                f"Confirmation: {bool(request.requires_confirmation)}",
                "",
                request.title,
                "",
                request.prompt,
                "",
                route_note,
            ]
        )
        if request.payload:
            lines.extend(
                [
                    "",
                    "Payload fields: " + ", ".join(sorted(request.payload)),
                ]
            )
        self.details_view.setPlainText("\n".join(lines))

    def _finish_selected(self, *, status: str) -> None:
        request_id = self._selected_request_id()
        if not request_id:
            return
        record = self._records_by_id.get(request_id)
        if record is None:
            return
        if status == "resolved" and record.request.target != "user":
            raise RuntimeError(
                "Requests to the Screph agent or application cannot be resolved from the user panel"
            )
        message = str(self.response_input.toPlainText() or "").strip()
        if status == "resolved" and not message:
            message = QCoreApplication.translate(
                "AgentIdeActionRequestsPanel", "Подтверждено пользователем."
            )
        resolution = AgentIdeActionResolution.create(
            request_id=request_id,
            status=status,
            responder="user",
            message=message,
        )
        record = self._store.resolve(resolution)
        self.response_input.clear()
        self.request_resolved.emit(record.as_dict())
        self.refresh()

    def _resolve_selected(self) -> None:
        self._finish_selected(status="resolved")

    def _reject_selected(self) -> None:
        self._finish_selected(status="rejected")
