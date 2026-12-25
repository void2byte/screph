"""Chat navigation in one workspace, with one existing task/review owner."""

import errno
from functools import partial
import logging

from PySide6.QtCore import QCoreApplication

from runtime.qt_jobs import QtJobController
from screph_storage import ArchiveError

from ..backends.contracts import API_KEY, CHATGPT_ACCOUNT, SCREPH_BACKENDS
from ..chat.session_storage import is_archived, mark_opened, restore_dialogue
from ..chat.workspace_store import AgentWorkspaceStore, session_title
from ..chat.task_state import AgentTaskState
from ..external.activity import client_title
from .roi_sessions import in_history, with_connected_agent
from .service import conversation_service
from .store import ConversationStore

logger = logging.getLogger(__name__)
_BACKEND_NAMES = {backend.id: backend.title for backend in SCREPH_BACKENDS}


def payment(settings, backend_id, profile_id=""):
    """Who pays for the model of a dialogue with this backend: one of ``BackendDescriptor.payments``."""
    from llm.core.errors import LLMNotConfiguredError
    from llm.core.profiles import LLMProfileService

    backend = next((item for item in SCREPH_BACKENDS if item.id == backend_id), None)
    if backend is not None and len(backend.payments) == 1:
        return backend.payments[0]
    profiles = LLMProfileService(settings)
    try:
        profile = profiles.get_profile(profile_id) if profile_id else profiles.resolve_profile(feature="agent")
    except (LLMNotConfiguredError, ValueError):
        return API_KEY
    return CHATGPT_ACCOUNT if profile.kind == "chatgpt" else API_KEY


def default_payment(settings):
    """The same for the dialogue which the person begins next."""
    return payment(settings, default_backend(settings))


def default_backend(settings):
    return settings.get_setting("ai_agent.agent.default_backend", "openhands")


class ConversationController:
    def __init__(self, workspace):
        self.workspace = workspace
        self._drafts = {}
        self._beside = ()  # a connected agent's dialogue shown while the window's own one is at work
        self.title, self.payment = "", API_KEY  # of the window's dialogue, as last read from its files
        self._returning = ""  # the archived dialogue the person is waiting for
        self._return_job = QtJobController(workspace)
        self._return_job.finished.connect(self._returned)
        controls = workspace.views.conversation_controls
        workspace.views.history_panel.new_requested.connect(self.new)
        workspace.views.history_panel.conversation_selected.connect(self.open)
        controls.backend_selected.connect(self.select_backend)
        controls.model_selected.connect(self.select_model)
        controls.source_selected.connect(self.select_codex_source)
        workspace.views.model_access.changed.connect(self._models_changed)
        binding = ConversationStore(workspace.store)
        if (not workspace._processing_history_read_only and not binding.path.exists()
                and not workspace.store.load_messages(limit=1)):
            self._initialize_binding(binding, self.default_backend())

    def default_backend(self):
        return default_backend(self.workspace._agent_settings_manager())

    def _initialize_binding(self, binding, backend_id):
        if backend_id == "openhands":
            from llm.core.profiles import LLMProfileService

            service = LLMProfileService(self.workspace._agent_settings_manager())
            selection = service.get_role_selection(self.workspace._llm_selector_role())
            model = selection.model_id
            if selection.profile_id and not model:
                try:
                    model = service.get_profile(selection.profile_id).model
                except Exception:
                    model = ""
            binding.select(backend_id, model, profile_id=selection.profile_id)
        elif backend_id == "codex":
            from runtime.agent_hosts.codex.settings import selected_source
            source = selected_source(self.workspace._agent_settings_manager())
            binding.select(backend_id, self._codex_role_model(source), profile_id=source)
        else:
            binding.select(backend_id)

    def _codex_role_model(self, source):
        """New account chats inherit the explicit model of their own LLM role."""
        if source != "chatgpt":
            return ""
        from llm.core.profiles import LLMProfileService
        from llm.core.errors import LLMNotConfiguredError

        service = LLMProfileService(self.workspace._agent_settings_manager())
        selection = service.get_role_selection(self.workspace._llm_selector_role())
        try:
            profile = service.get_profile(selection.profile_id)
        except LLMNotConfiguredError:
            return ""
        if profile.kind != "chatgpt":
            return ""
        return selection.model_id or profile.model

    def new(self, backend_id=None, *, context=None):
        """Another engine goes on about the same subject; the New button starts from the current selection."""
        w = self.workspace
        if w.conversation_navigation_locked() or w.is_chat_busy() or w._delegated_execution.waiter.active or getattr(w, "_coordination_managed", False):
            return
        store = AgentWorkspaceStore(sessions_root=w.store.sessions_root,
                                       mirror_project_history=w.store.mirror_project_history)
        context = context or (w.context if backend_id else w.dialogue_context())
        store.ensure_session(w._session_metadata(context))
        self._initialize_binding(ConversationStore(store), backend_id or self.default_backend())
        self._switch(store, context=context, created=True)

    def open(self, session_id):
        w = self.workspace
        from .coordination import conversation_coordinator
        if session_id == w.store.session_id:
            if w.history_read_only and not self._beside:  # Its task may run in another window.
                conversation_coordinator().focus(session_id, requester=w)
            self.show_own()
            return
        # Focusing an existing owner neither switches this store nor cancels
        # this task. The service validates the scope and prevents a second writer.
        if conversation_coordinator().focus(session_id, requester=w):
            return
        # Only IDs from this application's index can select a local store.
        selected = next((row for row in self.rows(limit=10_000) if row["session_id"] == session_id), None)
        meta = selected.get("metadata", {}) if selected else {}
        if w.conversation_navigation_locked() or w.is_chat_busy() or w._delegated_execution.waiter.active or getattr(w, "_coordination_managed", False):
            if with_connected_agent(meta) and not selected.get("archived"):
                # The agent may wait for an answer, and its page needs nothing of the work in this window.
                store = AgentWorkspaceStore(sessions_root=w.store.sessions_root, session_id=session_id,
                                            mirror_project_history=False)
                self._beside = session_id, ConversationStore(store).read()["conversation_id"]
                mark_opened(store.sessions_root, session_id)
                self.refresh()
                return
            self._refuse(QCoreApplication.translate("AgentWorkspaceWindow", "Дождитесь завершения текущего запроса агенту."))
            return
        if selected is None:
            self._refuse(QCoreApplication.translate(
                "AgentWorkspaceWindow", "Диалог занят другим окном агента или относится к другому проекту."))
            return
        if selected.get("archived"):
            self._return_from_archive(session_id)
            return
        processing = meta.get("category") == "image_processing"
        if processing and getattr(w.runtime, "roi_target", None) is None:
            from .roi_sessions import focus_session
            if focus_session(session_id):
                return
        store = AgentWorkspaceStore(sessions_root=w.store.sessions_root, session_id=session_id,
                                       mirror_project_history=w.store.mirror_project_history)
        self._switch(store, read_only=(with_connected_agent(meta)
                                       or processing and getattr(w.runtime, "roi_target", None) is None))

    def shows(self, conversation_id):
        """Whether the messages of this connected agent are on the screen."""
        return conversation_id in (self.workspace.connected_dialogue, *self._beside)

    def show_draft(self):
        """The unsent text which keeps the window open may belong to a dialogue that is not on the screen."""
        views, chat = self.workspace.views, self.workspace.views.connected_chat
        own = bool(views.task_edit.toPlainText() or views.frame_attachment.frames)
        if chat is None or (chat.field.toPlainText() if chat.isVisibleTo(self.workspace) else own):
            return
        if own:
            self.show_own()
        elif hidden := chat.hidden_draft():  # attached objects stand in any field
            self.open(conversation_service().session_id(hidden))

    @property
    def shown(self):
        """The session of the dialogue on screen and its number, "" for one of the Screph agent."""
        return self._beside or (self.workspace.store.session_id, self.workspace.connected_dialogue)

    def show_own(self):
        """Back from a dialogue shown beside the work of this window."""
        if self._beside:
            self._beside = ()
            self.refresh()

    def show_screph(self):
        """The dialogue of the Screph agent the person had here last, or a new one."""
        w = self.workspace
        if not w.history_read_only:
            self.show_own()
            return
        last = w.state_store.load().selected_session_id
        if last and last != w.store.session_id:
            self.open(last)
        if w.history_read_only:
            self.new()

    def return_to_connected(self):
        """After a start: the connected agent whose messages were on the screen last, once its project is open."""
        w = self.workspace
        last = w._load_workspace_state()[0].connected_session_id
        if last and last != w.store.session_id and any(
                row["session_id"] == last and not row.get("archived") for row in self.rows(limit=10_000)):
            self.open(last)

    def _return_from_archive(self, session_id):
        """Unpack the dialogue in a worker thread, then open it like any other."""
        self._returning = session_id
        self._refuse(QCoreApplication.translate("AgentWorkspaceWindow", "Диалог возвращается из архива…"))
        if not self._return_job.is_running:  # otherwise the running return starts this one when it ends
            root = self.workspace.store.sessions_root
            self._return_job.start("agent.dialogue.return", lambda _request, _token: self._restore(root, session_id))

    @staticmethod
    def _restore(root, session_id):
        try:
            restore_dialogue(root, session_id)
        except ArchiveError as error:
            logger.warning("agent.dialogue.not_returned session_id=%s", session_id, exc_info=True)
            return session_id, error.reason
        except OSError as error:
            logger.warning("agent.dialogue.not_returned session_id=%s", session_id, exc_info=True)
            return session_id, "no_space" if error.errno == errno.ENOSPC else "disk"
        return session_id, ""

    def _returned(self, result):
        session_id, reason = result.value if result.ok else (self._returning, "disk")
        wanted, self._returning = self._returning, ""
        if wanted and wanted != session_id:  # another archived dialogue was chosen meanwhile
            self.refresh()
            self.open(wanted)
        elif reason:
            self._refuse(self._not_returned_text(reason))
        elif wanted:
            self.workspace.views.status_label.clear()
            self.open(session_id)
        else:
            self.refresh()

    @staticmethod
    def _not_returned_text(reason):
        translate = QCoreApplication.translate
        if reason == "busy":
            return translate("AgentWorkspaceWindow", "Диалог занят другой программой. Повторите через минуту.")
        if reason == "no_space":
            return translate("AgentWorkspaceWindow",
                             "Диалог остался в архиве: на диске не хватает места, чтобы его распаковать.")
        if reason in {"damaged", "version"}:
            return translate("AgentWorkspaceWindow",
                             "Архив диалога повреждён, открыть его нельзя. Файл архива оставлен на месте.")
        if reason == "conflict":
            return translate("AgentWorkspaceWindow",
                             "На месте диалога появилась другая папка. Архив и папка оставлены без изменений.")
        if reason == "missing":
            return translate("AgentWorkspaceWindow", "Архива этого диалога больше нет.")
        return translate("AgentWorkspaceWindow",
                         "Диалог остался в архиве: не удалось записать его на диск. Подробности в журнале.")

    def close(self):
        """The window is closing: a dialogue on its way back stays returned, but nothing opens."""
        self._returning = ""

    def select_backend(self, backend_id):
        w = self.workspace
        if w.conversation_navigation_locked() or w.is_chat_busy() or w._delegated_execution.waiter.active or getattr(w, "_coordination_managed", False) or w._readonly_processing_history():
            return
        binding = ConversationStore(w.store)
        if binding.read()["backend_id"] == backend_id:
            return
        if w.store.load_messages(limit=1):
            self.new(backend_id)
        else:
            self._initialize_binding(binding, backend_id)
            self.refresh()

    def select_model(self, model_id):
        w = self.workspace
        if w.conversation_navigation_locked() or w.is_chat_busy() or w._delegated_execution.waiter.active or getattr(w, "_coordination_managed", False) or w._readonly_processing_history():
            return
        binding = ConversationStore(w.store)
        row = binding.read()
        if (row["backend_id"] == "codex" and row["profile_id"] == "opencodex"
                and (row["native_thread_id"] or w.store.load_messages(limit=1))
                and row["model_id"].partition("/")[0] != model_id.partition("/")[0]):
            self.new("codex")
            binding = ConversationStore(w.store)
        binding.select(row["backend_id"], model_id, profile_id=row["profile_id"])
        self.refresh()

    def select_codex_source(self, source):
        w = self.workspace
        if w.conversation_navigation_locked() or w.is_chat_busy() or w._delegated_execution.waiter.active or getattr(w, "_coordination_managed", False) or w._readonly_processing_history() or source not in {"chatgpt", "opencodex"}:
            return
        binding = ConversationStore(w.store)
        row = binding.read()
        if row["backend_id"] != "codex" or (row["profile_id"] or "chatgpt") == source:
            return
        if row["native_thread_id"] or w.store.load_messages(limit=1):
            self.new("codex")
            binding = ConversationStore(w.store)
        binding.select("codex", self._codex_role_model(source), profile_id=source)
        self.refresh()

    def select_connection_model(self, profile_id, model_id):
        w = self.workspace
        if w.conversation_navigation_locked() or w.is_chat_busy() or w._delegated_execution.waiter.active or getattr(w, "_coordination_managed", False) or w._readonly_processing_history():
            self.refresh()
            return
        binding = ConversationStore(w.store)
        row = binding.read()
        if row["backend_id"] != "openhands":
            return
        if row["profile_id"] != profile_id and (row["native_thread_id"] or w.store.load_messages(limit=1)):
            self.new("openhands")
            binding = ConversationStore(w.store)
        binding.select("openhands", model_id, profile_id=profile_id)
        self.refresh()

    def _keep_words(self, session_id, words):
        """Words dictated for a dialogue that has left the screen meanwhile."""
        if session_id == self.workspace.store.session_id:
            self.workspace.views.task_edit.append_text(words)
        else:
            text, frames = self._drafts.get(session_id, ("", ()))
            self._drafts[session_id] = "\n\n".join(filter(None, (text, words))), frames

    def _refuse(self, text):
        """The clicked row must not look open: select the real dialogue again and say why."""
        self.refresh()
        self.workspace.views.status_label.setText(text)

    def _switch(self, store, *, read_only=False, context=None, created=False):
        w = self.workspace
        if w.conversation_navigation_locked() or w.is_chat_busy() or w._delegated_execution.waiter.active or getattr(w, "_coordination_managed", False):
            return
        from .coordination import conversation_coordinator
        coordinator = conversation_coordinator()
        previous_context = w.context
        if context is not None:
            w.context = context
        try:
            # The window has just created this dialogue for itself: nobody else can own it.
            allowed = created or coordinator.can_open_history(store.session_id, requester=w, read_only=read_only)
        finally:
            w.context = previous_context
        if not allowed:
            self._refuse(QCoreApplication.translate("AgentWorkspaceWindow", "Диалог занят другим окном агента или относится к другому проекту."))
            return
        if not mark_opened(store.sessions_root, store.session_id) and is_archived(store.sessions_root, store.session_id):
            self._refuse(QCoreApplication.translate("AgentWorkspaceWindow", "Диалог только что убран в архив. Откройте его ещё раз."))
            return
        self._returning, self._beside = "", ()
        if context is None:
            context = w.dialogue_context(store)
        old_session_id = w.store.session_id
        if w.views.dictation is not None:
            w.views.dictation.leave(partial(self._keep_words, old_session_id))
        if hasattr(w, "subagents"):
            w.subagents.detach_views()
        w.queued_messages.leave()
        text = w.views.task_edit.toPlainText()
        frames = w.views.frame_attachment.snapshot_draft()
        if text or frames:
            self._drafts[w.store.session_id] = (text, frames)
        else:
            self._drafts.pop(w.store.session_id, None)
        coordinator.cancel_descendants(w)
        w._chat_execution.cancel()
        w.skills_controller.clear_selection()
        w._delegated_execution.revoke("conversation_changed")
        w._task_state.cancel()
        w._persist_task_state(refresh_view=False)
        if read_only:
            w._save_workspace_state()  # The next start returns to this dialogue, not to the history.
        w._discard_all_pending_preview_tokens()
        w.views.frame_attachment.clear()
        w._task_state = AgentTaskState()
        w.store = store
        # From here every guard and the ownership rules must see the mode of the new dialogue.
        w.show_history(read_only=read_only)
        w.context = context
        coordinator.window_switched(w, old_session_id)
        w.views.session_label.setText(store.session_id)
        w._pending_chat_turns.clear()
        w._pending_stream_messages.clear()
        w.set_invocation_context(w.context)
        w._recover_pending_actions_after_restart()
        w._reload_from_store()
        w.retranslate_ui()
        text, frames = self._drafts.pop(store.session_id, ("", ()))
        w.views.task_edit.show_draft(text)
        w.views.frame_attachment.restore_draft(frames)
        w._save_workspace_state()
        self.refresh()
        if w.connected_dialogue:
            w.views.status_label.clear()  # The page itself says who leads the dialogue.
        else:
            w._readonly_processing_history()
        w.conversation_changed.emit(store.session_id)

    def rows(self, *, limit=100):
        w = self.workspace
        current = w._session_metadata()
        # Scope before the visible limit, so newer chats in other projects cannot
        # crowd this project's history out of the navigation list.
        indexed = w.store.list_sessions(limit=10_000, archived=True)
        scoped = [row for row in indexed if in_history(current, row.get("metadata", {}))]
        # The limit bounds the files read for a row; an archived row is complete without them.
        visible = [row for row in scoped if not row.get("archived")][:limit]
        visible += [row for row in scoped if row.get("archived")]
        child = any(row["session_id"] == w.store.session_id and row.get("metadata", {}).get("parent_session_id")
                    for row in indexed)
        if not child and not any(row["session_id"] == w.store.session_id for row in visible):
            selected = next((row for row in scoped if row["session_id"] == w.store.session_id), None)
            visible.insert(0, selected or {"session_id": w.store.session_id, "metadata": current})
        return visible

    def refresh(self):
        w = self.workspace
        from .coordination import conversation_coordinator
        binding = ConversationStore(w.store).read()
        shown, connected = self.shown
        w.views.show_connected_dialogue(connected)
        w.follow_field()
        self.show_models(binding)
        w._sync_skill_button()
        rows = self.history_rows()
        self.title = next((row["title"] for row in rows if row["id"] == w.store.session_id), "")
        self.payment = payment(w._agent_settings_manager(), binding["backend_id"], binding["profile_id"])
        w.views.history_panel.render(rows, shown)
        conversation_coordinator().dialogues_changed.emit()
        w.views.history_panel.set_busy(w.conversation_navigation_locked() or w.is_chat_busy() or w._delegated_execution.waiter.active
                                      or getattr(w, "_coordination_managed", False), allow_navigation=True)
        # A history on screen takes no requests, and the shared selector saves the role's model at once.
        reads = w.history_read_only
        w.views.conversation_controls.setVisible(not reads)
        selector = w.views.llm_model_selector
        selector.setVisible(binding["backend_id"] != "codex" and not reads)
        if binding["backend_id"] == "openhands":
            selector.set_local_selection((binding["profile_id"], binding["model_id"]), excluded_sources=("chatgpt_account",))
        else:
            selector.set_local_selection(None)

    def show_models(self, binding=None):
        w = self.workspace
        # Codex in its own application and a dialogue led by somebody else need no model here.
        applies = not w.history_read_only and not w.views.external_surface
        w.views.show_model_access(binding or ConversationStore(w.store).read(), role=w._llm_selector_role(),
                                  applies=applies)

    def _models_changed(self):
        self.show_models()
        self.workspace.views.llm_model_selector.refresh()

    def history_rows(self):
        """Project existing local conversation records without changing native history."""
        w = self.workspace
        rows = self.rows()
        result = []
        for row in rows:
            if row.get("archived"):
                title, binding = row["title"], row
            else:
                store = AgentWorkspaceStore(sessions_root=w.store.sessions_root,
                                           session_id=row["session_id"], mirror_project_history=False)
                title = session_title(store.paths, row)
                binding = ConversationStore(store).read()
            subtitle = (client_title(binding["agent"]) if binding["backend_id"] == "external"
                        else _BACKEND_NAMES[binding["backend_id"]])
            if row.get("archived"):
                subtitle = QCoreApplication.translate("AgentWorkspaceWindow", "{agent} · в архиве").format(agent=subtitle)
            result.append({"id": row["session_id"],
                           "title": title or QCoreApplication.translate("AgentWorkspaceWindow", "Новый диалог"),
                           "category": row.get("metadata", {}).get("category", ""),
                           "subtitle": subtitle,
                           "date": str(row.get("updated_at") or row.get("created_at") or "")[:10]})
        return result
