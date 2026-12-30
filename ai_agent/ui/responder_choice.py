"""Who answers in the chat: the Screph agent, an agent on the line, or a chat of Claude Code and Codex to connect."""

from __future__ import annotations

from collections.abc import Callable
from functools import partial

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QAction, QActionGroup
from PySide6.QtWidgets import QMenu, QWidget

from ai_agent.backends.contracts import CODEX, SCREPH_BACKENDS
from runtime.agent_hosts.chats import CLAUDE_CODE, AgentChat
from runtime.agent_hosts.programs import APPLICATION, TERMINAL, AgentProgram
from ui_common.agent_chat.controls import ChatChoiceCombo
from ui_common.agent_dialogs import mark_human_only
from ui_common.icons import themed_icon

from .agent_messages import MessageRecipient
from .agent_roster import AgentRoster, agent_roster
from .chat_connector import EARLIER, HERE, NEVER, OTHERS, ChatConnector, chat_connector, chat_groups
from .message_captions import day_or_time
from .own_chats_window import show_own_chats
from .screph_dialogues import settings_window

SHOWN = {EARLIER: 12, HERE: 6, OTHERS: 6}  # the rest is in the window with the search
NAME_CHARS = 46


class ResponderMenu(QMenu):
    """``window`` is the window «Агенты» which shows the chosen dialogue. The content is made at each opening."""

    def __init__(self, window, *, connector: ChatConnector | None = None, roster: AgentRoster | None = None) -> None:
        super().__init__(window)
        self.setObjectName("agentResponderMenu")
        self.setToolTipsVisible(True)
        # The names of private chats are for the person: an agent does not go through them.
        mark_human_only(self)
        self._window = window
        self._connector, self._roster = connector or chat_connector(), roster or agent_roster()
        self._programs: dict[str, QMenu] = {}
        self._begins = False
        self._connector.changed.connect(self._changed)

    @property
    def _settings(self):
        return self._window._agent_settings_manager()

    def open_at(self, anchor: QWidget, *, begin: bool = False) -> None:
        """``begin``: only those with whom a new chat starts."""
        self._connector.refresh(self._settings)
        self._begins = begin
        self._fill()
        size, room = self.sizeHint(), anchor.screen().availableGeometry()
        place = anchor.mapToGlobal(QPoint(0, anchor.height()))
        if place.y() + size.height() > room.bottom():
            place = anchor.mapToGlobal(QPoint(0, -size.height()))
        self.popup(place)

    def _fill(self) -> None:
        self.clear()
        for menu in self._programs.values():
            menu.deleteLater()
        self._programs.clear()
        self._add_screph()
        if not self._begins:
            self._add_connected()
        self.addSection(self.tr("Подключить по MCP"))
        self._add_programs()
        other = self.addAction(self.tr("Другой агент или настройки…"))
        other.setObjectName("agentResponderOther")
        other.setEnabled(settings_window() is not None)
        other.triggered.connect(lambda: settings_window().external_agent_connection_requested.emit())

    # -- who is here

    def _add_screph(self) -> None:
        self.addSection(self.tr("Агент Screph"))
        backend = self._window.views.conversation_controls.backend
        connected = self._window.views.shows_connected
        group = QActionGroup(self)
        for item in SCREPH_BACKENDS:
            # Codex as an application of its own stands below.
            title = self.tr("Codex внутри Screph") if item is CODEX else item.title
            about = backend.itemData(backend.findData(item.id), Qt.ItemDataRole.ToolTipRole) or backend.toolTip()
            if self._begins:
                action = self._action(self, title, about)
                action.setIcon(themed_icon("plus"))
                action.setEnabled(not self._window.conversations.locked)
                action.triggered.connect(partial(self._begin_screph, item.id))
                if item.id == self._window.conversations.default_backend():
                    self.setActiveAction(action)  # Enter is enough for the usual one
                continue
            action = group.addAction(self._action(self, title, about))
            action.setCheckable(True)
            action.setChecked(not connected and backend.currentData() == item.id)
            action.setEnabled(connected or backend.isEnabled())
            action.triggered.connect(partial(self._choose_screph, item.id))

    def _begin_screph(self, backend_id: str, _checked: bool = False) -> None:
        self._window.conversations.new(backend_id, context=self._window.dialogue_context())
        self._window.focus_field()

    def _choose_screph(self, backend_id: str, _checked: bool = False) -> None:
        if self._window.views.shows_connected:
            self._window.conversations.show_screph()
        # The owner refuses the change itself while the work goes on.
        self._window.views.conversation_controls.backend_selected.emit(backend_id)

    def _add_connected(self) -> None:
        there = self._roster.connected_agents()
        if not there:
            return
        self.addSection(self.tr("Уже подключены"))
        shown = self._window.recipient if self._window.views.shows_connected else None
        for agent in there:
            name = _short(agent.chat_name or agent.title)
            action = self._action(self, f"{agent.agent} · {name}" if name else agent.agent, agent.hint)
            action.setCheckable(True)
            action.setChecked(shown is not None and bool(agent.conversation_id)
                              and shown.conversation_id == agent.conversation_id)
            action.triggered.connect(partial(self._write_to, agent))

    def _write_to(self, agent: MessageRecipient, _checked: bool = False) -> None:
        self._roster.open_connected(agent, self._window, lambda _number: self._window.focus_field())

    # -- what can be connected

    def _add_programs(self) -> None:
        programs = self._connector.programs
        if not programs:
            self.addAction(self.tr("Ищу Claude Code и Codex…") if programs is None else
                           self.tr("Claude Code и Codex на этом компьютере не найдены")).setEnabled(False)
            return
        for program in programs:
            menu = self._programs[program.name] = self.addMenu(program.name)
            menu.setObjectName("agentResponderProgram")
            menu.setToolTipsVisible(True)
            mark_human_only(menu)
            self._fill_program(menu, program)

    def _fill_program(self, menu: QMenu, program: AgentProgram) -> None:
        connector = self._connector
        for place, label, about in (
                (APPLICATION, self.tr("Новый чат в приложении"),
                 self.tr("Откроется приложение с готовой просьбой подключиться: останется нажать Enter.")),
                (TERMINAL, self.tr("Новый чат в терминале"),
                 self.tr("Откроется окно терминала, чат подключится сам. Настройки программы не меняются."))):
            if place in program.places:
                action = self._action(menu, label, about)
                action.setIcon(themed_icon("plus"))
                action.triggered.connect(partial(self._begin, program, place))
        known = {key: agent for key, agent in self._roster.known_chats().items() if agent.agent == program.name}
        groups = chat_groups([chat for chat in connector.chats if chat.program == program.name], known,
                             connector.project_path)
        titles = {EARLIER: self.tr("Подключались к этому проекту"), HERE: self.tr("Папка этого проекта"),
                  OTHERS: self.tr("Другие чаты")}
        for group, chats in groups.items():
            if chats:
                menu.addSection(titles[group])
            for chat in chats[:SHOWN[group]]:
                self._add_chat(menu, program, chat, known.get(chat.chat_id))
        if connector.reading:
            menu.addSection(self.tr("Читаю список чатов…"))
        elif program.name in connector.problems:
            menu.addSection(self.tr("Список чатов прочитать не удалось"))
        menu.addSeparator()
        menu.addAction(self.tr("Все чаты…")).triggered.connect(self.show_chats)

    def _add_chat(self, menu: QMenu, program: AgentProgram, chat: AgentChat, known: MessageRecipient | None) -> None:
        there = known is not None and known.state != "away"
        when = self.tr("на связи") if there else self.tr("открыт") if chat.process else (
            day_or_time(chat.changed) if chat.changed != NEVER else "")
        name = chat.name or self.tr("Без имени")
        action = self._action(menu, _short(name), "\n".join(filter(None, (
            name, chat.folder, self._what_happens(program, chat, there)))), when)
        if known is not None:
            action.setIcon(themed_icon("link"))
            font = action.font()
            font.setBold(True)
            action.setFont(font)
        if there:
            action.triggered.connect(partial(self._write_to, known))
        else:
            action.setEnabled(bool(self._connector.place_of(program)))
            action.triggered.connect(partial(self._connect, chat, known))

    def _what_happens(self, program: AgentProgram, chat: AgentChat, there: bool) -> str:
        if there:
            return self.tr("Откроется диалог с этим агентом.")
        if program.name == CLAUDE_CODE and TERMINAL not in program.places:
            return self.tr("Продолжить чат Claude Code можно только в терминале, а он не найден.")
        if program.name == CLAUDE_CODE and chat.process:
            return self.tr("Чат открыт в другом окне, поэтому в терминале продолжится его копия со всей перепиской.")
        return (self.tr("Чат продолжится в приложении.") if self._connector.place_of(program) == APPLICATION
                else self.tr("Чат продолжится в терминале."))

    def _begin(self, program: AgentProgram, place: str, _checked: bool = False) -> None:
        self._connector.begin(self._window, self._settings, program, place)

    def _connect(self, chat: AgentChat, known: MessageRecipient | None, _checked: bool = False) -> None:
        self._connector.connect_chat(self._window, self._settings, chat, known)

    def show_chats(self, _checked: bool = False) -> None:
        show_own_chats(self._window, self._settings, self._roster, self._connector)

    def _changed(self) -> None:
        """The lists have come while the person looks at the menu."""
        if not self.isVisible():
            return
        programs = self._connector.programs or ()
        if self._programs.keys() != {program.name for program in programs}:
            self._fill()
            return
        for program in programs:  # the open submenu stays open
            self._programs[program.name].clear()
            self._fill_program(self._programs[program.name], program)

    @staticmethod
    def _action(menu: QMenu, text: str, about: str, beside: str = "") -> QAction:
        action = QAction(text.replace("&", "&&") + (f"\t{beside}" if beside else ""), menu)
        action.setToolTip(about)
        menu.addAction(action)
        return action


class ResponderChoice(ChatChoiceCombo):
    """The value is the engine of the Screph agent, or the connected agent; the menu offers all who can answer."""

    open_menu: Callable[[QWidget], None] | None = None  # a window without other agents keeps the plain list

    def showPopup(self) -> None:
        if self.open_menu is None:
            super().showPopup()
        else:
            self.open_menu(self)


def _short(name: str) -> str:
    name = " ".join(name.split())
    return name if len(name) <= NAME_CHARS else name[:NAME_CHARS - 1].rstrip() + "…"


__all__ = ["ResponderChoice", "ResponderMenu"]
