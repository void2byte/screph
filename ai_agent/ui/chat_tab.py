"""The chat in the right panel of the Selector: another place for its window «Агенты», never a second chat."""

from __future__ import annotations

from functools import partial
import logging
from typing import Any, Mapping, Sequence

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer
from PySide6.QtWidgets import QStyle

from ai_agent.conversations.coordination import conversation_coordinator
from ui_common.application_shutdown import application_shutdown_barrier
from ui_common.application_surfaces import bring_forward

from .agent_messages import MessageRecipient, agent_messages
from .agent_roster import agent_roster
from .companion_agent import connected_agent
from .selector_integration import (
    build_selector_context, ensure_selector_agent_runtime, open_selector_agent_workspace)
from .workspace import shared_agent_workspace, show_agent_workspace

WINDOW_SIZE = QSize(900, 640)

logger = logging.getLogger(__name__)


class SelectorChatTab(QObject):
    """Moves the one chat widget between the tab and a window of its own; its work never notices the move."""

    def __init__(self, main_window: Any) -> None:
        super().__init__(main_window)
        self._main_window = main_window
        self._tabs = main_window.info_dock_tabs
        self._geometry = None  # of the window, for its next time
        self._comes_with_program = False
        self._agent, self._followed = None, ""  # whom the character stands for; the dialogue it has brought here
        self._tabs.chat_requested.connect(self._enter)
        self._tabs.chat_shown.connect(self.follow, Qt.ConnectionType.QueuedConnection)
        main_window.installEventFilter(self)

    @property
    def workspace(self):
        return getattr(self._main_window, "ai_agent_workspace", None)

    def holds_chat(self) -> bool:
        workspace = self.workspace
        return workspace is not None and workspace.parentWidget() is self._tabs.chat_place

    def on_screen(self) -> bool:
        return self._tabs.chat_on_screen()

    def in_sight(self) -> bool:
        """The person sees the chat itself in the tab."""
        return self.holds_chat() and self.on_screen()

    def task_window(self, session_id):
        """The MCP task owns the review. The Selector owns its field and object picker."""
        window = self.workspace
        if window is None:
            return None
        task = conversation_coordinator().owner_window(session_id, window.store.sessions_root)
        if task is not None and task.runtime is window.runtime and task.connected_task:
            return task
        return None

    def _waiting_task(self):
        runtime = getattr(self._main_window, "ai_agent_runtime", None)
        waiting = [task for task in conversation_coordinator().windows()
                   if task.runtime is runtime and task.connected_task
                   and task.live_dialogue().state == "decision"]
        return waiting[0] if len(waiting) == 1 else None

    @staticmethod
    def _show_waiting(window, task) -> bool:
        if task is None or window.has_live_task() or window.views.draft_pending():
            return False
        window.conversations.open(task.store.session_id)
        return window.store.session_id == task.store.session_id

    def open_waiting(self) -> bool:
        """A single waiting review can be shown directly from the Selector's badge."""
        task = self._waiting_task()
        if task is None:
            return False
        window = self._make()
        if window is None or not self._show_waiting(window, task):
            return False
        if not self.in_sight() and not window.isVisible():
            self._tabs.show_chat()
            self._dock()
        window.bring_to_person()
        return True

    def follow_agent(self, agent) -> None:
        """``agent``: ``CompanionAgent``. The panel shows the dialogue in which its work goes on."""
        self._agent = agent
        agent.changed.connect(self._show_agent)

    def _show_agent(self) -> None:
        """Once for each dialogue: afterwards the person may open another one."""
        if self._agent is None or not self.in_sight():
            return
        agent, window = connected_agent(agent_messages(), self._agent.key), self.workspace
        session = agent.store_session if agent is not None else ""
        if not session or session == self._followed or window.has_live_task() or window.views.draft_pending():
            return
        if window.conversations.shown[0] != session:
            if all(row["session_id"] != session for row in window.conversations.rows(limit=10_000)):
                return  # of another project, or not written yet
            window.conversations.open(session)
        self._followed = session

    # -- a message about the objects of a menu

    @property
    def recipient(self) -> MessageRecipient | None:
        """The agent whose dialogue is open now, otherwise the one written to last."""
        return self.workspace.recipient if self._is_open() else agent_messages().last(self.workspace)

    def _is_open(self) -> bool:
        workspace = self.workspace
        return self.in_sight() if self.holds_chat() else workspace is not None and workspace.is_open()

    def message(self, references: Sequence[Mapping[str, Any]]) -> None:
        """An open chat stays on its dialogue, otherwise the one with the agent written to last comes up."""
        if self._is_open():
            self._write(show_agent_workspace(self.workspace), references)
            return
        last = agent_messages().last(self.workspace)
        if last is None or last.own:
            self._write(self._open_own(last), references)
            return
        window = self._message_window()
        if window is None:
            return
        window.views.status_label.clear()  # a refusal of the window will stand here alone
        agent_roster().open_connected(last, window, partial(self._write_to, last.agent, window, references))

    def _open_own(self, last: MessageRecipient | None):
        if last is not None and last.conversation_id:
            other = next((window for window in conversation_coordinator().windows()
                          if window.store.session_id == last.conversation_id and window.owner is self._main_window
                          and window is not self.workspace), None)
            if other is not None:
                return show_agent_workspace(other)
        window = open_selector_agent_workspace(self._main_window)
        window.conversations.show_screph()
        return window

    def _message_window(self):
        self._tabs.show_chat()
        window = self._make()
        if window is not None and not self.holds_chat():
            self._dock()
        return window

    def _write_to(self, agent: str, window, references: Sequence[Mapping[str, Any]], conversation_id: str) -> None:
        """The objects are for this dialogue alone: no other field gets them when it has not opened."""
        shows = next((item for item in (window, *conversation_coordinator().windows())
                      if item.owner is self._main_window and item.attachments is not None
                      and item.conversations.shown[1] == conversation_id), None)
        if shows is not None:
            self._write(shows, references)
            return
        line = window.views.status_label
        line.setText(" ".join(filter(None, (line.text(), self.tr(
            "Объекты не приложены: диалог с агентом {agent} не открылся.").format(agent=agent)))))

    @staticmethod
    def _write(window, references: Sequence[Mapping[str, Any]]) -> None:
        if window.history_read_only and not window.views.shows_connected:
            window.conversations.show_screph()  # what is on the screen can only be read
        window.focus_field()
        window.attach(references)

    # -- its place

    def take_in(self) -> None:
        """The person puts the chat into the panel."""
        if self._main_window.isMinimized():
            bring_forward(self._main_window)
        self._tabs.show_chat()
        self._enter()

    def move_out(self) -> None:
        """The person wants the chat in a window of its own."""
        self._undock()
        bring_forward(self.workspace)
        self.workspace.focus_field()

    def settle(self) -> None:
        """Before any showing: a tab which the person sees shows the chat itself, any other gives it back."""
        workspace = self.workspace
        if not self.on_screen():
            if self.holds_chat():
                self._undock()
        elif not (workspace.isVisible() or workspace.compact):
            self._dock()

    def follow(self) -> None:
        """The tab has come on the screen, or the window has closed: a visible tab without the chat takes it."""
        barrier = application_shutdown_barrier()
        if barrier.quitting or barrier.quit_admission_in_progress or not self.on_screen():
            return
        if self._make() is not None:
            self.settle()
            self._show_agent()

    def close_chats(self) -> None:
        """The Selector is closing for good. Qt would delete its chats without a closing of their own."""
        for window in conversation_coordinator().windows():
            if window.owner is self._main_window:
                window.close()

    def come_with_program(self) -> None:
        """The person has put the program away: a chat that needs them comes up when they return to it."""
        self._comes_with_program = True

    def eventFilter(self, watched, event) -> bool:
        # A floating panel gets no event of its own when the minimized program returns.
        if event.type() in (QEvent.Type.Show, QEvent.Type.WindowStateChange) and not watched.isMinimized():
            QTimer.singleShot(0, self, self._program_returned)
        return super().eventFilter(watched, event)

    def _program_returned(self) -> None:
        comes, self._comes_with_program = self._comes_with_program, False
        if comes and self.holds_chat() and self.workspace._task_state.phase == "awaiting_confirmation":
            self.workspace.bring_to_person(activate=False)
        else:
            self.follow()

    def _enter(self) -> None:
        if (workspace := self._make()) is None:
            return
        self._dock()
        if self._show_waiting(workspace, self._waiting_task()):
            return
        self._show_agent()
        if not self._tabs.bar.hasFocus():  # the arrow keys go on choosing between the tabs
            bring_forward(workspace)
            workspace.focus_field()

    def _make(self):
        """None when the chat has not opened: its place says why and offers to try again."""
        workspace = failure = None
        try:
            workspace = self.workspace or shared_agent_workspace(
                self._main_window, runtime=ensure_selector_agent_runtime(self._main_window),
                context=build_selector_context(self._main_window))
        except Exception as error:
            logger.exception("agent.selector_chat_open_failed")
            failure = str(error)
        self._tabs.chat_place.set_failure(failure)
        return workspace

    def _dock(self) -> None:
        workspace = self.workspace
        if not self.holds_chat():
            if workspace.windowHandle() is not None:
                self._geometry = workspace.saveGeometry()
            with workspace.moving():
                workspace.setParent(self._tabs.chat_place, Qt.WindowType.Widget)
                workspace.setMinimumSize(0, 0)  # the layout of a window has set its own
                workspace.setWindowState(Qt.WindowState.WindowNoState)
                self._tabs.chat_place.hold(workspace)
        workspace.show()

    def _undock(self) -> None:
        """Leaves the window hidden: how it comes up is for the one who shows it."""
        if not self.holds_chat():
            return
        workspace = self.workspace
        with workspace.moving():
            workspace.setParent(self._main_window, Qt.WindowType.Window)
            self._tabs.chat_place.release()
            if self._geometry is not None:
                workspace.restoreGeometry(self._geometry)
            else:
                screen = self._main_window.screen().availableGeometry().adjusted(40, 40, -40, -40)
                workspace.setGeometry(QStyle.alignedRect(
                    Qt.LayoutDirection.LeftToRight, Qt.AlignmentFlag.AlignCenter,
                    WINDOW_SIZE.boundedTo(screen.size()), screen))


def install_selector_chat_tab(main_window: Any) -> SelectorChatTab:
    main_window.agent_chat_tab = SelectorChatTab(main_window)
    return main_window.agent_chat_tab


__all__ = ["SelectorChatTab", "install_selector_chat_tab"]
