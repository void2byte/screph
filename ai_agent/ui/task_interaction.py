"""Host-only responses and explicit continuation after a user's project edits."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid
from ui_common import notifications

from ai_agent.adapters.user_input import REQUEST_USER_INPUT_ACTION
from ai_agent.contracts import ActionStatus
from ai_agent.settings_access import agent_refusal, agent_refusal_text
from .user_input_request import AgentUserInputRequest
from .workspace_records import _action_request_from_record


def _questions(record):
    return dict(record.get("metadata") or {}).get("preview_payload", {}).get("questions", [])


class AgentTaskInteraction:
    def __init__(self, workspace):
        self.workspace = workspace
        self._records: list[dict] = []
        self._active: dict | None = None
        self._dialog: AgentUserInputRequest | None = None
        self._clearing = False
        self._notified: set[tuple[str, ...]] = set()
        self._review_popup = None

    @staticmethod
    def is_question(record):
        return record.get("action_kind") == REQUEST_USER_INPUT_ACTION

    @property
    def pending(self):
        return bool(self._active or self._records)

    @property
    def question(self):
        """The first question the agent waits with; "" when it asks nothing."""
        record = self._active or next(iter(self._records), None)
        return str(_questions(record)[0]["question"]) if record and _questions(record) else ""

    def queue(self, records):
        self._records.extend(dict(record) for record in records if self.is_question(record))

    def present_next(self):
        window = self.workspace
        if window.is_chat_busy() or window._task_state.phase != "awaiting_confirmation":
            return
        if not self._active and self._records:
            self.present(self._records.pop(0))

    def present(self, record):
        window = self.workspace
        pending = window._pending_preview_tokens.get(str(record.get("id") or ""))
        if not pending or not self.is_question(record):
            return
        self._active = dict(record)
        token = pending[0]
        questions = _questions(record)
        if not notifications.announce_away(
                window, QCoreApplication.translate('AgentUserInputRequest', 'Агент ждёт ответа'),
                key=token, waiting=lambda: self._asks(token),
                present=lambda: self._show_question(token, questions, sound=False)):
            self._show_question(token, questions)
        window.views.status_label.setText(QCoreApplication.translate('AgentWorkspaceWindow', 'Агент ждёт вашего ответа.'))
        window.views.continue_edits_btn.hide()

    def _asks(self, token) -> bool:
        pending = self._active and self.workspace._pending_preview_tokens.get(str(self._active.get("id") or ""))
        return bool(pending and pending[0] == token)

    def _show_question(self, token, questions, *, sound=True):
        self.workspace._compact_chat.require_attention()
        if self._dialog is None:
            self._dialog = AgentUserInputRequest(self.workspace)
            self._dialog.answers_submitted.connect(self._answer)
            self._dialog.request_cancelled.connect(self._cancel)
        self._dialog.present(token, questions, sound=sound)

    def _answer(self, token, answers):
        window, record = self.workspace, self._active
        if not record or self._clearing:
            return
        pending = window._pending_preview_tokens.get(str(record.get("id") or ""))
        if not pending or token != pending[0] or window.is_chat_busy():
            return
        request = _action_request_from_record(record, context=window.context, preview_token=token)
        if request.request_id not in window._task_state.pending_action_ids:
            return
        if code := agent_refusal(window.runtime.settings_access.load(), request.context, reading=True):
            window.stop_task()
            window.views.status_label.setText(agent_refusal_text(code))
            return
        adapter = window.runtime.action_router.adapters.get("user_input")
        result = adapter.answer(token, answers, request_id=request.request_id, context=window.context)
        window._take_pending_preview_token(record)
        window._append_action_result(phase="user_answer", result=result, source_record=record, request=request)
        self._active = None
        if result.status == ActionStatus.APPLIED:
            questions = result.output_payload["questions"]
            lines = []
            for question in questions:
                answer = answers[question["id"]]
                labels = {option["id"]: option["label"] for option in question.get("options", [])}
                lines.append(f"{question['question']}\n{labels.get(answer, answer)}")
            window.store.append_message(role="user", content="\n\n".join(lines),
                                        metadata={"input_channel": "question_response", "task_id": window._task_state.task_id})
            window._refresh_transcript_view()
        if window._task_state.decide(request.request_id, decision="approved", result=result):
            QTimer.singleShot(0, window._resume_after_confirmation)
        window._persist_task_state()
        window._restore_chat_input_after_terminal_decision()

    def _cancel(self, token):
        if self._clearing or not self._active:
            return
        window = self.workspace
        pending = window._pending_preview_tokens.get(str(self._active.get("id") or ""))
        if pending and pending[0] == token:
            record, self._active = self._active, None
            window._delegated_execution.revoke("user_cancelled")
            window._reject_action_record(record)

    def clear(self):
        self._clearing = True
        try:
            self._active = None
            self._records.clear()
            if self._dialog is not None:
                self._dialog.cancel_request()
            if self._review_popup is not None and isValid(self._review_popup):
                self._review_popup.close()
            self._review_popup = None
        finally:
            self._clearing = False

    def notify_review(self):
        window = self.workspace
        if self.pending or window.is_chat_busy() or window._task_state.phase != "awaiting_confirmation":
            return
        identity = tuple(sorted(window._task_state.pending_action_ids))
        if not identity or identity in self._notified:
            return
        self._notified.add(identity)
        scoped_notification = getattr(window, "notify_scoped_action_review", None)
        scoped = callable(scoped_notification) and scoped_notification()
        if notifications.announce_away(
                window, QCoreApplication.translate('AgentWorkspaceWindow', 'Агент ждёт проверки'), key=identity,
                waiting=lambda: (window._task_state.phase == "awaiting_confirmation"
                                 and not window._task_state.pending_action_ids.isdisjoint(identity)),
                present=lambda: window._compact_chat.require_attention(actions=True)) or scoped:
            return
        window._compact_chat.require_attention(actions=True)
        QApplication.beep()
        self._review_popup = notifications.information(
            window, QCoreApplication.translate('AgentWorkspaceWindow', 'Агент ждёт проверки'), QCoreApplication.translate('AgentWorkspaceWindow', 'Посмотрите предложение на вкладке «Действия». Подтвердите его или измените проект и нажмите «Продолжить с моими изменениями».'))

    def continue_with_user_changes(self):
        window = self.workspace
        if window.is_chat_busy() or window._task_state.phase != "awaiting_confirmation" or self.pending:
            return
        try:
            window._delegated_execution.accept_user_changes()
            action_ids = tuple(window._task_state.pending_action_ids)
            window._discard_all_pending_preview_tokens()
            for action_id in action_ids:
                window._task_state.decide(action_id, decision="user_edited")
            window.store.append_timeline_event(
                kind="task_user_edited", surface=str(window.context.source),
                competence=str(window.context.competence),
                metadata={"task_id": window._task_state.task_id, "discarded_action_ids": list(action_ids)},
            )
            window._persist_task_state()
            window._refresh_actions_view()
            window._resume_after_confirmation()
        except (ValueError, RuntimeError) as exc:
            window.views.status_label.setText(QCoreApplication.translate('AgentWorkspaceWindow', 'Не удалось продолжить задачу: {reason}').format(reason=str(exc)))
