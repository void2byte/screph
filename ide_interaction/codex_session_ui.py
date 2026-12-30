"""Non-modal presentation of the native coding session owner."""
from PySide6.QtCore import QTimer, QCoreApplication, Qt
from PySide6.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton
from runtime.agent_hosts.general_stop import general_stop
from ui_common.agent_dialogs import mark_human_only
from ui_common.agents_stop import AgentsStoppedRow, StopAllAgentsButton


class CodexSessionDialog(QDialog):
    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.session = session
        self._displayed_approval = None
        self._announced = None
        self.destroyed.connect(lambda _owner=None: session.stop())
        self.setObjectName("codexSessionDialog")
        self.setWindowTitle("Screph · Codex")
        self.resize(760, 480)
        layout = QVBoxLayout(self)
        self.status = QLabel(self)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.output = QPlainTextEdit(self)
        self.output.setReadOnly(True)
        self.approval = QLabel(self)
        self.approval.setTextFormat(Qt.TextFormat.PlainText)
        self.approval.setWordWrap(True)
        layout.addWidget(self.status)
        layout.addWidget(self.output, 1)
        layout.addWidget(self.approval)
        layout.addWidget(AgentsStoppedRow(self))
        actions = QHBoxLayout()
        self.accept = QPushButton(self.tr("Разрешить действие"), self)
        self.decline = QPushButton(self.tr("Отклонить"), self)
        mark_human_only(self.accept)
        mark_human_only(self.decline)
        self.stop_button = QPushButton(self.tr("Остановить Codex"), self)
        self.start_button = QPushButton(self.tr("Запустить задачу"), self)
        self.start_button.setObjectName("codexDraftStart")
        self.start_button.clicked.connect(self._start_draft)
        self.accept.clicked.connect(lambda: self._answer_approval(True))
        self.decline.clicked.connect(lambda: self._answer_approval(False))
        self.stop_button.clicked.connect(session.stop)
        for button in (self.start_button, self.accept, self.decline, self.stop_button):
            actions.addWidget(button)
        actions.addWidget(mark_human_only(StopAllAgentsButton(self)))
        layout.addLayout(actions)
        self.timer = QTimer(self)
        self.timer.setInterval(150)
        self.timer.timeout.connect(self._poll)
        self.timer.start()
        from i18n.translation_manager import get_translation_manager
        get_translation_manager(session.settings).register_widget(self)
        self.refresh()

    def retranslate_ui(self):
        self.accept.setText(self.tr("Разрешить действие"))
        self.decline.setText(self.tr("Отклонить"))
        self.stop_button.setText(self.tr("Остановить Codex"))
        self.start_button.setText(self.tr("Запустить задачу"))
        self.refresh()

    def _start_draft(self):
        self.start_button.setEnabled(False)
        try:
            self.session.start(wait_until_ready=False)
        except Exception:
            # Session owner records the precise failure for the normal status UI.
            pass
        self.refresh()

    def _answer_approval(self, approved):
        pending = self._displayed_approval
        if pending is None:
            return
        self._displayed_approval = None
        self.accept.setEnabled(False)
        self.decline.setEnabled(False)
        self.session.answer_approval(approved, request_id=pending["request_id"],
                                     thread_id=pending["thread_id"], turn_id=pending["turn_id"])

    def refresh(self):
        state = self.session.snapshot()
        usage = state["usage"]
        tokens = str(usage["totalTokens"]) if usage is not None else self.tr("ещё не получен")
        status = {"draft": self.tr("Черновик — запрос агенту не отправлен"), "starting": self.tr("Подготовка"), "running": self.tr("Выполняется"),
                  "waiting_approval": self.tr("Ожидается разрешение"), "completed": self.tr("Завершено"),
                  "cancelled": self.tr("Отменено"), "failed": self.tr("Ошибка")}.get(state["status"], state["status"])
        self.status.setText(self.tr("Модель: {model} · Состояние: {status} · Расход токенов: {tokens}").format(
            model=state["model"], status=status, tokens=tokens))
        text = state["result"] or state["message"]
        if self.output.toPlainText() != text:
            self.output.setPlainText(text)
        pending = state["approval"]
        self._displayed_approval = pending
        self.approval.setText(self.tr("Codex запрашивает разрешение:\n") + pending["command"] if pending else "")
        self.accept.setVisible(bool(pending))
        self.decline.setVisible(bool(pending))
        self.accept.setEnabled(bool(pending))
        self.decline.setEnabled(bool(pending))
        self.stop_button.setEnabled(not self.session.done)
        self.start_button.setVisible(state["status"] == "draft")
        self.start_button.setEnabled(
            state["status"] == "draft" and not self.session.done and not general_stop().active())
        if self.session.done:
            self.timer.stop()

    def _poll(self):
        self.refresh()
        pending = self._displayed_approval
        identity = pending and pending["request_id"]
        if pending and identity != self._announced:
            from ui_common import notifications
            self._announced = identity
            notifications.announce_away(
                self, self.tr("Агент ждёт разрешения"), key=(id(self), identity),
                waiting=lambda: bool(self._displayed_approval and self._displayed_approval["request_id"] == identity),
                present=lambda: None)

    def closeEvent(self, event):
        if not self.session.done:
            self.session.stop()
        super().closeEvent(event)


def show_coding_session(window, workspace):
    from .codex_session import sessions, stop_all
    from pathlib import Path
    match = next((s for s in reversed(sessions()) if s.workspace == Path(workspace).resolve()), None)
    if match is None:
        return
    dialogs = getattr(window, "_codex_session_dialogs", None)
    if dialogs is None:
        window._codex_session_dialogs = dialogs = []
        QCoreApplication.instance().aboutToQuit.connect(stop_all)
    for old in tuple(dialogs):
        if old.session is not match and old.session.done:
            old.close()
            old.deleteLater()
            dialogs.remove(old)
    existing = next((d for d in dialogs if d.session is match), None)
    dialog = existing or CodexSessionDialog(match, window)
    if existing is None:
        dialogs.append(dialog)
    dialog.show()
    dialog.raise_()
    return dialog
