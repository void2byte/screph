"""One press connects a chat of Claude Code or Codex: the dialogue in Screph opens at once and the chat comes to it."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import logging
import os
from pathlib import Path
import time

from PySide6.QtCore import QCoreApplication, QObject, Signal
from PySide6.QtWidgets import QMessageBox
from shiboken6 import isValid

from ai_agent.conversations.service import conversation_service
from ai_agent.external.access import set_connected_agents_access
from ai_agent.external.chat_launch import ChatLaunch, ChatNotOpened, check_launch, open_chat
from ai_agent.settings_access import AIAgentSettingsAccess
from runtime.agent_hosts.chats import CLAUDE_CODE, CODEX, AgentChat, ChatsUnavailable, claude_chats, codex_chats
from runtime.agent_hosts.programs import APPLICATION, TERMINAL, AgentProgram, installed_programs
from runtime.qt_jobs import QtJobController
from ui_common.agent_dialogs import mark_human_only
from ui_common.non_blocking_dialogs import show_non_blocking_action_message

from .agent_messages import AgentMessages, MessageRecipient, agent_messages, connecting_prompt
from .screph_dialogues import settings_window

logger = logging.getLogger(__name__)
KEEP_SECONDS = 30  # a list of chats this old is read again when the person opens the menu
NEVER = datetime.min.replace(tzinfo=timezone.utc)
EARLIER, HERE, OTHERS = "earlier", "here", "others"


def read_chats(settings_manager) -> tuple[list[AgentChat], dict[str, str]]:
    """The chats, the latest first, and what went wrong by program."""
    readers = {CODEX: lambda: codex_chats(settings_manager), CLAUDE_CODE: claude_chats}
    chats, problems = [], {}
    with ThreadPoolExecutor(len(readers)) as pool:
        for program, answer in {program: pool.submit(read) for program, read in readers.items()}.items():
            try:
                chats += answer.result()
            except ChatsUnavailable as error:
                problems[program] = error.code
    return sorted(chats, key=lambda chat: chat.changed, reverse=True), problems


def chat_groups(chats: Sequence[AgentChat], known: Mapping[str, MessageRecipient],
                project: str) -> dict[str, list[AgentChat]]:
    """Those with a dialogue in this project come first, also when their program no longer lists them."""
    listed = {chat.chat_id for chat in chats}
    earlier = [chat for chat in chats if chat.chat_id in known]
    earlier += [_closed(agent) for key, agent in known.items() if key not in listed]
    earlier.sort(key=lambda chat: (known[chat.chat_id].state != "away", chat.changed), reverse=True)
    rest = [chat for chat in chats if chat.chat_id not in known]
    here = [chat for chat in rest if _leads_to(chat.folder, project)]
    return {EARLIER: earlier, HERE: here, OTHERS: [chat for chat in rest if chat not in here]}


def _closed(agent: MessageRecipient) -> AgentChat:
    written = agent.written_at or agent.answered_at
    return AgentChat(agent.agent, agent.chat_id, agent.chat_name, agent.chat_folder,
                     datetime.fromisoformat(written) if written else NEVER)


def _project_name(path: str) -> str:
    """Empty for one which the person has not named."""
    if not path:
        return ""
    from screen_selector.selector.persistence.data_manager import AUTO_SAVE_FILENAME

    return "" if Path(path).name == AUTO_SAVE_FILENAME else Path(path).stem


def _leads_to(folder: str, project: str) -> bool:
    """The chat works in the folder of the project or over it; the home folder and a disk are over everything."""
    if not folder or not project:
        return False
    place, file = Path(folder), Path(project)
    return file.is_relative_to(place) and place != Path(place.anchor) and not Path.home().is_relative_to(place)


@dataclass(frozen=True, slots=True)
class _Order:
    window: object  # the window «Агенты» which shows the dialogue
    settings: object
    launch: ChatLaunch
    conversation_id: str = ""  # empty: a new dialogue, made once nothing stands in the way


class ChatConnector(QObject):
    """One per program, in the GUI thread. The lists of chats are read only when the person asks for them."""

    changed = Signal()  # ``programs`` or ``chats``
    _created = Signal(object, str)  # the order and the number of its dialogue

    def __init__(self, messages: AgentMessages | None = None, *, read: Callable = read_chats,
                 programs: Callable = installed_programs) -> None:
        super().__init__(QCoreApplication.instance())
        self._messages = messages or agent_messages()
        self._read, self._find = read, programs
        self.programs: tuple[AgentProgram, ...] | None = None  # None: not looked for yet
        self.chats: list[AgentChat] = []
        self.problems: dict[str, str] = {}
        self._read_at = 0.0
        self._order: _Order | None = None
        self._programs_job, self._chats_job, self._launch_job = (QtJobController(self) for _ in range(3))
        self._programs_job.finished.connect(self._have_programs)
        self._chats_job.finished.connect(self._have_chats)
        self._launch_job.finished.connect(self._launched)
        self._created.connect(self._show)

    # -- what there is

    @property
    def project_path(self) -> str:
        return self._messages.project_path

    @property
    def reading(self) -> bool:
        return self._chats_job.is_running

    def look(self, settings) -> None:
        """Which programs are installed: no list of the person's is opened for this."""
        if not self._programs_job.is_running:
            self._programs_job.start("agent.programs", lambda _request, _token: self._find(settings))

    def refresh(self, settings, *, again: bool = False) -> None:
        """The person has opened a list of chats."""
        self.look(settings)
        if not self.reading and (again or not self._read_at or time.monotonic() - self._read_at > KEEP_SECONDS):
            self._chats_job.start("agent.chats", lambda _request, _token: self._read(settings))

    def _have_programs(self, result) -> None:
        found = result.value if result.ok else self.programs or ()
        if found != self.programs:
            self.programs = found
            self.changed.emit()

    def _have_chats(self, result) -> None:
        if result.ok:
            self.chats, self.problems = result.value
            self._read_at = time.monotonic()
        else:
            self.problems = {CODEX: "failed", CLAUDE_CODE: "failed"}
        self.changed.emit()

    def program(self, name: str) -> AgentProgram | None:
        return next((program for program in self.programs or () if program.name == name), None)

    @staticmethod
    def place_of(program: AgentProgram, former: str = "") -> str:
        """Where an existing chat goes on. Claude Code has no link to one, so it goes on in a terminal alone."""
        places = [place for place in program.places if program.name != CLAUDE_CODE or place == TERMINAL]
        return former if former in places else places[0] if places else ""

    # -- the commands

    def begin(self, window, settings, program: AgentProgram, place: str) -> None:
        """A new chat."""
        self._start(_Order(window, settings, self._launch_of(program, place)))

    def connect_chat(self, window, settings, chat: AgentChat, known: MessageRecipient | None = None) -> None:
        """An existing chat; one which has a dialogue in this project comes back to it."""
        program = self.program(chat.program)
        place = self.place_of(program, known.chat_place if known else "") if program else ""
        if not place:
            self._explain(window, settings, ChatNotOpened("absent"), None, chat.program)
            return
        self._start(_Order(window, settings, self._launch_of(program, place, chat),
                           known.conversation_id if known else ""))

    def again(self, window, settings, agent: MessageRecipient) -> None:
        """The agent of a dialogue is not on the line: the same chat, or a new one when Screph does not know it."""
        if self.programs is None:  # the window was opened a moment ago
            self.programs = self._find(settings)
        if agent.chat_id:
            self.connect_chat(window, settings, _closed(agent), agent)
        elif (program := self.program(agent.agent)) is not None:
            place = agent.chat_place if agent.chat_place in program.places else program.places[-1]
            self._start(_Order(window, settings, self._launch_of(program, place), agent.conversation_id))
        else:
            self._explain(window, settings, ChatNotOpened("absent"), None, agent.agent)

    def _launch_of(self, program: AgentProgram, place: str, chat: AgentChat | None = None) -> ChatLaunch:
        project = self.project_path
        return ChatLaunch(program, place, chat, project=project,
                          title=" · ".join(filter(None, ("Screph", _project_name(project)))))

    def _start(self, order: _Order) -> None:
        if self._launch_job.is_running:
            return
        if not AIAgentSettingsAccess(order.settings).connected_agents_enabled():
            self._ask_access(order)
            return
        self._order = order
        order.window.views.say(self.tr("Открываю чат {program}…").format(program=order.launch.program.name))
        self._launch_job.start("agent.chat.open", lambda _request, _token: self._run(order))

    def _run(self, order: _Order) -> ChatNotOpened | None:
        """In a worker. The dialogue exists before its chat, so the chat gets its number with the first message."""
        try:
            self._open(order)
        except ChatNotOpened as error:
            return error

    def _open(self, order: _Order) -> None:
        launch = order.launch
        command = check_launch(order.settings, launch)
        chat = launch.chat
        about = {"program": launch.program.name, "place": launch.place,
                 **({"id": chat.chat_id, "name": chat.name, "folder": chat.folder} if chat else {})}
        number = order.conversation_id
        if number:
            self._messages.remember_chat(number, about)
        else:
            number = self._messages.invite(about)
        self._created.emit(order, number)
        open_chat(order.settings, launch, command, connecting_prompt(
            number, os.getpid(), _project_name(launch.project)))

    def _show(self, order: _Order, conversation_id: str) -> None:
        if isValid(order.window):
            order.window.views.say("")
            order.window.conversations.open(conversation_service().session_id(conversation_id))
            order.window.focus_field()

    def _launched(self, result) -> None:
        order, self._order = self._order, None
        self._read_at = 0.0  # there is another chat now
        error = result.value if result.ok else ChatNotOpened("failed")
        if error is None or order is None or not isValid(order.window):
            return
        order.window.views.say("")
        if error.code == "asked":
            self._ask_entry(order, error.detail)
        else:
            self._explain(order.window, order.settings, error, order, order.launch.program.name)

    # -- the questions; only the person answers them

    def _ask_access(self, order: _Order) -> None:
        def allow():
            set_connected_agents_access(order.settings, True)
            if AIAgentSettingsAccess(order.settings).connected_agents_enabled():
                self._start(order)

        self._ask(order.window, self.tr("Доступ агентов к Screph выключен"), self.tr(
            "Подключённым агентам закрыт доступ к проекту и программе. Открыть его? Закрыть доступ снова можно "
            "в настройках агентов."), [(self.tr("Открыть доступ и чат"), allow)])

    def _ask_entry(self, order: _Order, status: str) -> None:
        name = order.launch.program.name
        text = (self.tr("В настройках {program} записан другой экземпляр Screph. Заменить его этим?")
                if status == "differs" else self.tr(
                    "Приложение {program} узнаёт о Screph из своих настроек. Добавить туда сервер «screph»? "
                    "Остальные настройки не изменятся.")).format(program=name)
        if name == CODEX:
            text += " " + self.tr("Codex не будет спрашивать разрешения на инструменты Screph: изменения проекта "
                                  "показывает сама Screph.")
        actions = [(self.tr("Заменить и открыть") if status == "differs" else self.tr("Добавить и открыть"),
                    lambda: self._start(replace(order, launch=replace(order.launch, entry_allowed=True))))]
        self._ask(order.window, self.tr("Подключение {program}").format(program=name), text,
                  actions + self._terminal(order))

    def _terminal(self, order: _Order | None) -> list[tuple[str, Callable[[], None]]]:
        if order is None or order.launch.place != APPLICATION or TERMINAL not in order.launch.program.places:
            return []
        return [(self.tr("Открыть в терминале"),
                 lambda: self._start(replace(order, launch=replace(order.launch, place=TERMINAL))))]

    def _explain(self, window, settings, error: ChatNotOpened, order: _Order | None, program: str) -> None:
        text = {
            "absent": self.tr("{program} на этом компьютере не найден."),
            "program": self.tr("В папке Screph нет файлов подключения. Установите Screph заново."),
            "python": self.tr("Screph не нашла Python, который запускает подключение. Выберите его в настройках, "
                              "в разделе «Компоненты и среды»."),
            "settings": self.tr("Настройки {program} изменить не удалось, Screph их не тронула."),
        }.get(error.code, self.tr("Чат {program} не открылся.")).format(program=program)
        actions = self._terminal(order) if error.code in ("settings", "failed") else []
        if (settings_owner := settings_window()) is not None:
            actions = [*actions, (self.tr("Другие способы…"), settings_owner.external_agent_connection_requested.emit)]
        self._ask(window, self.tr("Подключение {program}").format(program=program), text, actions, warning=True)

    def _ask(self, window, title: str, text: str, actions: Sequence[tuple[str, Callable[[], None]]], *,
             warning: bool = False) -> None:
        dialog = QMessageBox(window.window())
        dialog.setObjectName("chatConnectorQuestion")
        dialog.setIcon(QMessageBox.Icon.Warning if warning else QMessageBox.Icon.Question)
        dialog.setWindowTitle(title)
        dialog.setText(text)
        buttons = {dialog.addButton(label, QMessageBox.ButtonRole.AcceptRole): action for label, action in actions}
        dialog.addButton(self.tr("Закрыть") if warning else self.tr("Отмена"), QMessageBox.ButtonRole.RejectRole)
        mark_human_only(dialog)
        show_non_blocking_action_message(dialog, buttons, owner=window.window())


_connector: ChatConnector | None = None


def chat_connector() -> ChatConnector:
    """The one of this program; the GUI thread makes it."""
    global _connector
    if _connector is None or not isValid(_connector):
        _connector = ChatConnector()
    return _connector


__all__ = ["EARLIER", "HERE", "NEVER", "OTHERS", "ChatConnector", "chat_connector", "chat_groups", "read_chats"]
