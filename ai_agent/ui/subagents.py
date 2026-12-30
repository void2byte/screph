"""Parent-owned subagent presentation; execution and drain stay with the coordinator."""
from __future__ import annotations

from PySide6.QtCore import QEvent, Qt, Signal, Slot
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QLabel, QMainWindow,
    QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)
from shiboken6 import isValid


class SubagentDetailDialog(QDialog):
    """Closing this viewer never closes or cancels the technical chat owner."""

    released = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("agentSubagentDetail")
        self.setModal(False)
        self.resize(900, 640)
        self._child = None
        self._original_flags = None
        self._label = ""
        layout = QVBoxLayout(self)
        self.host = QWidget(self)
        self.host.setObjectName("agentSubagentDetailHost")
        self._host_layout = QVBoxLayout(self.host)
        self._host_layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.host, 1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.finished.connect(self.release_view)
        self.retranslate_ui()

    def show_child(self, child, label):
        if not isinstance(child, QWidget) or isinstance(child, QMainWindow) or not isValid(child):
            raise ValueError("subagent.widget_required")
        if child is not self._child:
            self.release_view()
            self._child = child
            self._original_flags = child.windowFlags()
            child.setParent(self.host, Qt.WindowType.Widget)
            self._host_layout.addWidget(child)
        self._label = str(label)
        self.retranslate_ui()
        child.show()
        self.show()
        self.raise_()
        self.activateWindow()

    @Slot()
    def release_view(self):
        child, self._child = self._child, None
        if child is not None and isValid(child):
            child.hide()
            self._host_layout.removeWidget(child)
            child.setParent(None, self._original_flags)
            child.hide()
        self._original_flags = None
        if child is not None:
            self.released.emit()

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Субагент: {name}").format(name=self._label)
                            if self._label else self.tr("Переписка субагента"))
        self.buttons.button(QDialogButtonBox.StandardButton.Close).setText(self.tr("Закрыть"))

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)


class _SubagentRow(QFrame):
    def __init__(self, operation_id, panel):
        super().__init__(panel)
        self.setObjectName("agentSubagentRow")
        self.setProperty("operation_id", operation_id)
        self.operation_id = operation_id
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 2, 0, 2)
        self.label = QLabel(self)
        self.label.setObjectName("agentSubagentName")
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setWordWrap(True)
        self.status = QLabel(self)
        self.status.setObjectName("agentSubagentStatus")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.open = QPushButton(self)
        self.open.setObjectName("agentSubagentOpen")
        self.stop = QPushButton(self)
        self.stop.setObjectName("agentSubagentStop")
        self.open.clicked.connect(lambda: panel.open_child(operation_id))
        self.stop.clicked.connect(lambda: panel.cancel_child(operation_id))
        layout.addWidget(self.label, 1)
        layout.addWidget(self.status)
        layout.addWidget(self.open)
        layout.addWidget(self.stop)


class SubagentsPanel(QWidget):
    """A projection of ``subagents/open_child/cancel_child`` public owner APIs.

    Add this panel to the parent's chat layout. The root's normal Stop/close
    continues to cancel descendants. ``detach_views`` only releases presentation
    before parent teardown; the service retains every running/draining owner.
    """

    def __init__(self, workspace, *, coordinator=None, parent=None):
        super().__init__(parent if parent is not None else workspace)
        if coordinator is None:
            from ai_agent.conversations.coordination import conversation_coordinator
            coordinator = conversation_coordinator()
        self.workspace = workspace
        self.coordinator = coordinator
        self.setObjectName("agentSubagentsPanel")
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self._rows = {}
        self._data = {}
        self._review_shown = set()
        self._detached = False
        self._suspended = False
        self.detail = SubagentDetailDialog(workspace)
        self._detail_operation = None
        self.detail.released.connect(self._release_child)
        self.destroyed.connect(self.detail.release_view)
        self.destroyed.connect(self.detail.deleteLater)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.title = QLabel(self)
        self.title.setObjectName("agentSubagentsTitle")
        layout.addWidget(self.title)
        self.scroll = QScrollArea(self)
        self.scroll.setObjectName("agentSubagentsScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._row_host = QWidget(self.scroll)
        self._row_layout = QVBoxLayout(self._row_host)
        self._row_layout.setContentsMargins(0, 0, 0, 0)
        self._row_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.scroll.setWidget(self._row_host)
        layout.addWidget(self.scroll)
        self.error = QLabel(self)
        self.error.setObjectName("agentSubagentsError")
        self.error.setWordWrap(True)
        self.error.hide()
        layout.addWidget(self.error)
        coordinator.changed.connect(self.refresh)
        workspace.conversation_changed.connect(self._conversation_changed)
        workspace.installEventFilter(self)
        # QObject emits destroyed before deleting children: detach the live
        # owner from the viewer before Qt can destroy the parent's descendants.
        workspace.destroyed.connect(self._dispose)
        self.retranslate_ui()
        self.refresh()

    @Slot()
    def refresh(self):
        if self._detached:
            return
        try:
            rows = self.coordinator.subagents(self.workspace)
        except (ValueError, RuntimeError):
            self.error.setText(self.tr("Не удалось прочитать состояние субагентов."))
            self.error.show()
            self.show()
            return
        self.error.hide()
        data = {row["operation_id"]: row for row in rows}
        for operation_id in set(self._rows) - data.keys():
            widget = self._rows.pop(operation_id)
            self._row_layout.removeWidget(widget)
            widget.deleteLater()
            self._review_shown.discard(operation_id)
            if self._detail_operation == operation_id:
                self.detail.reject()
                self._detail_operation = None
        self._data = data
        for operation_id, row in data.items():
            if operation_id not in self._rows:
                self._rows[operation_id] = _SubagentRow(operation_id, self)
                self._row_layout.addWidget(self._rows[operation_id])
            self._render_row(self._rows[operation_id], row)
            needs_review = row["state"] in {"awaiting_confirmation", "awaiting_user_input"}
            if not needs_review:
                self._review_shown.discard(operation_id)
            elif not self._suspended and operation_id not in self._review_shown:
                self._review_shown.add(operation_id)
                self.open_child(operation_id)
        if self.detail._child is not None and isValid(self.detail._child):
            self._prepare_child_view(self.detail._child)
        self._bound_list_height()
        self.setVisible(bool(data))

    def _render_row(self, widget, row):
        widget.label.setText(str(row.get("label") or self.tr("Субагент")))
        widget.status.setText(self._status_text(row))
        widget.open.setText(self.tr("Переписка"))
        widget.open.setAccessibleName(self.tr("Открыть переписку субагента"))
        widget.stop.setText(self.tr("Остановить"))
        widget.stop.setAccessibleName(self.tr("Остановить задачу субагента"))
        widget.stop.setEnabled(not row["terminal"] and row["state"] != "cancelling")

    def _status_text(self, row):
        state = row["state"]
        if state in {"completed", "failed", "cancelled", "blocked"} and not row["cleanup_complete"]:
            return self.tr("Завершение…")
        return {
            "running": self.tr("Выполняется"), "pending": self.tr("Ожидает запуска"),
            "awaiting_confirmation": self.tr("Ожидает подтверждения"),
            "awaiting_user_input": self.tr("Ожидает ответа"),
            "awaiting_job": self.tr("Ожидает операцию"), "ready_to_resume": self.tr("Продолжение"),
            "cancelling": self.tr("Остановка…"), "completed": self.tr("Завершён"),
            "failed": self.tr("Ошибка"), "blocked": self.tr("Приостановлен"),
            "cancelled": self.tr("Остановлен"),
            "interrupted": self.tr("Прерван"),
        }.get(state, self.tr("Состояние недоступно"))

    @staticmethod
    def _prepare_child_view(child):
        # AgentWorkspaceWindow is a QWidget. Keep its ordinary review/actions
        # pipeline, while conversation navigation belongs only to the parent.
        if not isinstance(child, QWidget) or isinstance(child, QMainWindow) or not isValid(child):
            raise ValueError("subagent.widget_required")
        views = child.views
        views.history_panel.hide()
        views.conversation_controls.set_displayed(False)
        views.composer_menu.removeAction(views.conversation_controls.options_menu.menuAction())
        views.llm_model_selector.hide()
        views.codex_desktop_btn.hide()
        views.reopen_codex_btn.hide()
        views.offer_compact(False)
        views.decisions.offer_explanation(False)  # this view has no field
        views.task_mode_combo.hide()
        views.composer_frame.hide()

    def open_child(self, operation_id):
        if self._detached or self._suspended or operation_id not in self._data:
            return
        try:
            child = self.coordinator.open_child(self.workspace, operation_id)
            self._prepare_child_view(child)
            self.detail.show_child(child, self._data[operation_id].get("label") or self.tr("Субагент"))
            self._detail_operation = operation_id
            self.error.hide()
        except (ValueError, RuntimeError):
            self.error.setText(self.tr("Не удалось открыть переписку субагента."))
            self.error.show()

    def cancel_child(self, operation_id):
        if self._detached or operation_id not in self._data:
            return
        try:
            self.coordinator.cancel_child(self.workspace, operation_id)
            self.error.hide()
            self.refresh()
        except (ValueError, RuntimeError):
            self.error.setText(self.tr("Не удалось остановить задачу субагента."))
            self.error.show()

    @Slot()
    def detach_views(self):
        self.detail.release_view()
        self.detail.hide()
        self._detail_operation = None

    @Slot(str)
    def _conversation_changed(self, _session_id):
        self.detach_views()
        self._review_shown.clear()
        self.refresh()

    @Slot()
    def _release_child(self):
        operation_id, self._detail_operation = self._detail_operation, None
        if operation_id is not None:
            try:
                self.coordinator.release_child(self.workspace, operation_id)
            except (ValueError, RuntimeError):
                # The root may already be closing; the widget is detached and
                # the coordinator still owns any outstanding technical drain.
                pass

    def _bound_list_height(self):
        button_height = max((row.open.sizeHint().height() for row in self._rows.values()), default=0)
        row_height = max(button_height, 2 * self.fontMetrics().lineSpacing()) + 4
        self.scroll.setMaximumHeight(3 * row_height + 2 * self._row_layout.spacing())

    @Slot()
    def _dispose(self):
        self._detached = True
        self.detach_views()

    def eventFilter(self, watched, event):
        if watched is self.workspace and event.type() == QEvent.Type.Close:
            self._suspended = True
            self.detach_views()
        elif watched is self.workspace and event.type() == QEvent.Type.Show:
            self._suspended = False
            self.refresh()
        return super().eventFilter(watched, event)

    def retranslate_ui(self):
        self.title.setText(self.tr("Субагенты"))
        self.detail.retranslate_ui()
        for operation_id, widget in self._rows.items():
            self._render_row(widget, self._data[operation_id])
        self._bound_list_height()

    def changeEvent(self, event):
        if event.type() in {QEvent.Type.LanguageChange, QEvent.Type.FontChange}:
            self.retranslate_ui()
        super().changeEvent(event)

