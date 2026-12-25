"""Bind the Code history presentation to owned native conversation identities."""
from PySide6.QtCore import QCoreApplication, QObject

from ..agent_core.conversation_history import CodegenConversationHistory


class CodegenConversationHistoryController(QObject):
    def __init__(self, widget):
        super().__init__(widget)
        self.widget = widget
        self.store = None
        self.identity = None
        self._busy = False
        self._restoring = False
        self._save_error = False
        widget.chat_history_panel.conversation_selected.connect(self.select)
        widget.chat_history_panel.new_requested.connect(self.new)

    def set_scope(self, scope):
        store = CodegenConversationHistory(scope)
        if self.store is not None and self.store.scope_key == store.scope_key:
            return self.identity
        if self._busy:
            raise ValueError("Finish or stop the Code turn before switching workspace.")
        if not self.save():
            raise ValueError("Save the current Code conversation before switching scope.")
        identity = store.ensure_selected()
        snapshot = store.transcript(identity.conversation_id)
        self._restore(snapshot)
        self.store, self.identity = store, identity
        self._save_error = False
        self.render()
        return identity

    def _restore(self, snapshot):
        self._restoring = True
        try:
            self.widget._chat.restore_snapshot(snapshot, self.widget.chat_view)
            self.widget.chat_input.clear()
            skills = getattr(self.widget, "chat_skills_controller", None)
            if skills is not None:
                skills.clear_selection()
            activity = getattr(self.widget, "agent_activity_controller", None)
            if activity is not None:
                activity.replace_plan([])
                activity.replace_steps([])
        finally:
            self._restoring = False

    def save(self):
        if self.store is None or self.identity is None or self._restoring:
            return True
        try:
            self.store.save_transcript(self.identity.conversation_id, self.widget._chat.snapshot())
            self._save_error = False
            self.render()
            return True
        except (ValueError, OSError, RuntimeError):
            import logging
            logging.getLogger(__name__).exception("Cannot save Code chat history")
            if not self._save_error:
                self._save_error = True
                self.widget._set_status_message(QCoreApplication.translate("CodegenWidget", "Не удалось сохранить историю диалога."), color="red")
            return False

    def render(self):
        if self.store is None:
            return
        self.widget.chat_history_panel.render([
            # Empty stored titles stay empty so ChatHistoryPanel owns its
            # translated default, including later LanguageChange events.
            {"id": row["id"], "title": row["title"],
             "subtitle": {"codex": "Codex", "openhands": "OpenHands"}.get(
                 self.identity.backend, QCoreApplication.translate("CodegenWidget", "Подключение не настроено"))}
            for row in self.store.rows()
        ], self.identity.conversation_id)

    def set_busy(self, busy):
        self._busy = bool(busy)
        self.widget.chat_history_panel.set_busy(self._busy)

    def select(self, conversation_id):
        if self._busy or self.store is None:
            return
        try:
            snapshot = self.store.transcript(conversation_id)
            self.widget._chat.validate_snapshot(snapshot)
            if not self.save():
                return
            identity = self.store.select(conversation_id)
            self._restore(snapshot)
            self.identity = identity
            self.widget.agent_conversation_replay_controller.set_identity(identity)
            self.widget.agent_chat_controller.refresh_action_requests()
            self.render()
        except (ValueError, OSError, RuntimeError) as exc:
            self.widget._set_status_message(QCoreApplication.translate("CodegenWidget", "Не удалось открыть диалог: ") + str(exc), color="red")

    def new(self):
        if self._busy or self.store is None:
            return
        try:
            if not self.save():
                return
            self.identity = self.store.new()
            self._restore({"messages": [], "events": []})
            self.widget.agent_conversation_replay_controller.set_identity(self.identity)
            self.widget.agent_chat_controller.refresh_action_requests()
            self.render()
        except (ValueError, OSError, RuntimeError) as exc:
            self.widget._set_status_message(QCoreApplication.translate("CodegenWidget", "Не удалось создать диалог: ") + str(exc), color="red")
