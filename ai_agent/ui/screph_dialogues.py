"""The dialogues of the Screph agent as recipients of a message the person writes in another window."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import replace
import logging
from typing import Any

from PySide6.QtCore import QCoreApplication, Qt
from shiboken6 import isValid

from ai_agent.backends.contracts import SCREPH_BACKENDS
from ai_agent.chat.workspace_store import session_title
from ai_agent.conversations.controller import default_backend
from ai_agent.conversations.coordination import conversation_coordinator
from ai_agent.conversations.message_log import MessageRefused
from ai_agent.conversations.native_history import takes_images
from ai_agent.conversations.service import ConversationService, MessageImage, check_message, conversation_service
from ai_agent.model_access import model_access
from ai_agent.settings_access import AIAgentSettingsAccess, agent_refusal
from runtime.agent_hosts.general_stop import general_stop
from ui_common.application_surfaces import application_surface_registry, bring_forward

from .agent_messages import MessageRecipient, SentMessage
from .execution_surface import selected_surface

translate = QCoreApplication.translate
logger = logging.getLogger(__name__)


class ScrephDialogues:
    """For the GUI thread: each dialogue of this agent lives in a window, and several may be open.

    The person's stop of all agents hides none of them: a message waits in its dialogue until it is lifted.
    """

    def __init__(self, service: ConversationService | None = None) -> None:
        self._service = service or conversation_service()

    def rows(self) -> tuple[MessageRecipient, ...]:
        """The open dialogues, then a new one; nothing while the agent is switched off."""
        rows = []
        for window in conversation_coordinator().windows():
            try:
                if window.is_open() and self._takes(window) and window.views.messages:
                    rows.append(self._row(window))
            except Exception:  # a dialogue that cannot be read hides nobody else
                logger.warning("agent.dialogue.not_read session=%s", window.store.session_id, exc_info=True)
        if (place := self._place()) is not None:
            settings = place[1].settings_manager
            backend = default_backend(settings)
            issue = default_model_issue(settings)
            rows.append(MessageRecipient(
                "", "", translate("AgentMessages", "Агент Screph"), translate("AgentMessages", "новый диалог"),
                translate("AgentMessages", "не прочтёт: новые запросы получает Codex") if _codex_leads(settings)
                else translate("AgentMessages", "ждёт кнопки «Разрешить продолжить»") if general_stop().active()
                else issue or translate("AgentMessages", "прочтёт сразу"), False, own=True,
                configure_model=open_model_connections if issue else None,
                takes_pictures=takes_images(AIAgentSettingsAccess(settings).load(), backend)))
        return tuple(rows)

    def send(self, recipient: MessageRecipient, text: str, *, objects: Iterable[Mapping[str, Any]] = (),
             images: Iterable[MessageImage] = (), channel: str = "text") -> SentMessage:
        objects, images = list(objects), list(images)
        check_message(text, bool(objects or images))
        window = self._window(recipient.conversation_id) if recipient.conversation_id else self._begin()
        if window is None:
            raise MessageRefused("codex_leads" if any(
                other.store.session_id == recipient.conversation_id and other.queued_messages.codex_leads()
                for other in conversation_coordinator().windows()) else "dialogue_closed")
        message_id = window.queued_messages.receive(text, objects=objects, images=images, channel=channel)
        try:
            row = self._row(window, message_id)
        except Exception:  # the message is in the dialogue: a refusal would make the person send it twice
            logger.exception("agent.dialogue.not_read session=%s", window.store.session_id)
            row = replace(recipient, conversation_id=window.store.session_id)
        return SentMessage(row, message_id, int(message_id.rpartition("-")[2]))

    def show(self, recipient: MessageRecipient) -> None:
        """Bring the dialogue forward; one that has been closed opens again."""
        from .workspace import show_agent_workspace

        window = self._window(recipient.conversation_id)
        if window is not None:
            show_agent_workspace(window)
        elif (place := self._place()) is not None:
            open_shared(*place).conversations.open(recipient.conversation_id)

    def recipient(self, session_id: str) -> MessageRecipient | None:
        window = self._window(session_id)
        return self._row(window) if window is not None else None

    def transcript(self, session_id):
        window = self._window(session_id)
        return tuple(window.views.messages.values()) if window is not None else None

    def last(self, window) -> MessageRecipient | None:
        """The dialogue of this window, also when it is closed; None when the person has not written there."""
        return self._row(window) if self._takes(window) and window.queued_messages.written_at else None

    def _takes(self, window) -> bool:
        """The dialogue belongs to the open project or to none."""
        if (not window.is_general
                or window.context is not None and window.context.source == "runtime_workbench"  # it works in a session
                or not window.queued_messages.available()
                or agent_refusal(AIAgentSettingsAccess(window.runtime.settings_manager).load(), reading=True)):
            return False
        metadata = window.store.load_session_metadata()
        return (self._service.project.owns(metadata)
                or not (metadata.get("project_path") or metadata.get("document")))

    def _window(self, session_id: str):
        return next((window for window in conversation_coordinator().windows()
                     if window.store.session_id == session_id and window.is_open() and self._takes(window)), None)

    @staticmethod
    def _row(window, message_id: str = "") -> MessageRecipient:
        messages, store = window.queued_messages, window.store
        title = session_title(store.paths, {"session_summary": store.load_session_summary()})
        hint, needs_model = messages.reads(message_id)
        return MessageRecipient(
            store.session_id, "", translate("AgentMessages", "Агент Screph"),
            title or translate("AgentMessages", "без названия"), hint, False,
            configure_model=open_model_connections if needs_model else None,
            written_at=messages.written_at, own=True, takes_pictures=messages.takes_pictures)

    @staticmethod
    def _place() -> tuple[str, Any] | None:
        """The window whose agent begins a new dialogue."""
        return next((place for place in agents_places() if not agent_refusal(
            AIAgentSettingsAccess(place[1].settings_manager).load(), reading=True)), None)

    def _begin(self):
        """A window with a new dialogue: the shared one unless it has work or a draft."""
        from .workspace import create_attached_workspace, show_agent_workspace

        if (place := self._place()) is None:
            return None
        if _codex_leads(place[1].settings_manager):
            raise MessageRefused("codex_leads")
        shared = getattr(place[1], "ai_agent_workspace", None)
        if shared is None or _is_free(shared):
            shared = open_shared(*place)
            before = shared.store
            shared.conversations.new()
            if shared.store is not before:
                return shared
        window = create_attached_workspace(place[1], runtime=shared.runtime, context=shared.dialogue_context(),
                                           mirror_project_history=True)
        window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        return show_agent_workspace(window)


def open_shared(kind: str, owner):
    """The window «Агенты» of this Selector or of the settings."""
    if kind == "selector":
        from .selector_integration import open_selector_agent_workspace as open_workspace
    else:
        from .settings_integration import open_settings_agent_workspace as open_workspace
    return open_workspace(owner)


def default_model_issue(settings) -> str:
    if _codex_leads(settings) or general_stop().active():
        return ""
    chosen = default_backend(settings)
    backend = next((item for item in SCREPH_BACKENDS if item.id == chosen), None)
    return model_access(settings, backend).issue if backend is not None else ""


def _codex_leads(settings) -> bool:
    """New dialogues go to the application Codex, so a message would wait in one that nobody reads."""
    return selected_surface(settings) == "codex_desktop"


def _is_free(window) -> bool:
    queue = window.queued_messages.queue
    return not (window.has_live_task() or window.views.draft_pending() or window.conversation_navigation_locked()
                or queue is not None and queue.waiting)


def settings_window():
    registry = application_surface_registry()
    return next(iter(registry.windows("settings")), None) if registry is not None else None


def open_agent_settings() -> None:
    if (settings := settings_window()) is not None:
        settings.open_ai_agent_settings()
        bring_forward(settings)


def open_model_connections() -> None:
    if (settings := settings_window()) is not None:
        settings.open_llm_settings()
        bring_forward(settings)


def agents_places() -> list[tuple[str, Any]]:
    """The windows that can have the window «Агенты», the best one first: a Selector on the screen, the settings."""
    registry = application_surface_registry()
    if registry is None:
        return []
    return ([("selector", window) for window in registry.windows("selector") if window.isVisible()]
            + [("settings", window) for window in registry.windows("settings")])


def open_agents_window(requester=None):
    """The window «Агенты»: the one already on the screen, otherwise that of the best place."""
    from .workspace import show_agent_workspace

    places = agents_places()
    tab = getattr(requester, "agent_chat_tab", None)
    if tab is not None and tab.open_waiting():
        return tab.workspace
    for _kind, owner in places:
        window = getattr(owner, "ai_agent_workspace", None)
        if window is not None and isValid(window) and window.isVisible():
            return show_agent_workspace(window)
    return open_shared(*places[0]) if places else None


__all__ = ["ScrephDialogues", "agents_places", "open_agent_settings", "open_agents_window",
           "open_model_connections", "open_shared",
           "settings_window"]
