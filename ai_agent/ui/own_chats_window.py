"""The chats a person already has in Codex and Claude Code: find one and go on in it."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import logging
from pathlib import Path

from PySide6.QtCore import QEvent, QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout)

from ai_agent.conversations.service import conversation_service
from runtime.agent_hosts.chats import (
    CLAUDE_CODE, CODEX, AgentChat, ChatsUnavailable, claude_chats, codex_chats)
from runtime.dependencies.codex import CodexRuntimeError
from runtime.qt_jobs import QtJobController
from ui_common import notifications
from ui_common.agent_dialogs import mark_human_only

from .agent_roster import AgentRoster
from .message_captions import clock
from .screph_dialogues import settings_window

logger = logging.getLogger(__name__)
_KEY = Qt.ItemDataRole.UserRole
WRITE, OPEN, CONNECT = "write", "open", "connect"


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


class OwnChatsWindow(QDialog):
    """The lists are read when the person opens the window. ``agents`` is the window «Агенты»."""

    def __init__(self, agents, settings_manager, roster: AgentRoster, *,
                 read: Callable = read_chats) -> None:
        super().__init__(agents.window())
        self.setObjectName("ownChatsWindow")
        # The names of private chats are for the person: an agent does not go through them.
        mark_human_only(self)
        self._agents, self._settings, self._roster, self._read = agents, settings_manager, roster, read
        self._chats: list[AgentChat] = []
        self._problems: dict[str, str] = {}
        self._connected: dict[str, object] = {}
        self.jobs = QtJobController(self)
        self.jobs.finished.connect(self._have)

        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        self.search = QLineEdit(self)
        self.search.setObjectName("ownChatsSearch")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        row.addWidget(self.search, 1)
        self.program = QComboBox(self)
        self.program.setObjectName("ownChatsProgram")
        for program in ("", CODEX, CLAUDE_CODE):
            self.program.addItem(program, program)
        self.program.currentIndexChanged.connect(self._filter)
        row.addWidget(self.program)
        layout.addLayout(row)

        self.tree = QTreeWidget(self)
        self.tree.setObjectName("ownChatsRows")
        self.tree.setColumnCount(2)
        self.tree.setHeaderHidden(True)
        self.tree.setRootIsDecorated(False)
        self.tree.setItemsExpandable(False)
        self.tree.setExpandsOnDoubleClick(False)
        self.tree.setIndentation(10)
        self.tree.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.tree.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.tree.header().setMinimumSectionSize(1)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.setStyleSheet("QTreeWidget::item { padding: 5px 2px; }")
        self.tree.itemActivated.connect(lambda item, _column: self._act(item.data(0, _KEY)))
        layout.addWidget(self.tree, 1)

        self.status = QLabel(self)
        self.status.setObjectName("ownChatsStatus")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, parent=self)
        self.buttons.button(QDialogButtonBox.StandardButton.Close).setAutoDefault(False)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.setMinimumSize(420, 320)
        self.resize(640, 560)
        roster.changed.connect(self._agents_changed)
        self.retranslate_ui()

    def present(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()
        self.search.setFocus()
        if not self.jobs.is_running:
            read, settings = self._read, self._settings
            self.jobs.start("own_chats", lambda _request, _token: read(settings))
        self._say()

    def _have(self, result) -> None:
        if result.ok:
            self._chats, self._problems = result.value
        else:
            self._problems = {CODEX: "failed", CLAUDE_CODE: "failed"}
        self._fill()

    # -- the rows

    def _agents_changed(self) -> None:
        if self.isVisible() and self._chats and self._roster.connected_chats().keys() != self._connected.keys():
            self._fill()

    def _fill(self) -> None:
        self._connected = self._roster.connected_chats()
        project = conversation_service().project.path
        current = self.tree.currentItem()
        chosen = current.data(0, _KEY) if current is not None else None
        scroll = self.tree.verticalScrollBar().value()
        here = [chat for chat in self._chats if _leads_to(chat.folder, project)]
        self.tree.setUpdatesEnabled(False)
        with QSignalBlocker(self.tree):
            self.tree.clear()
            others = [chat for chat in self._chats if chat not in here]
            for title, chats in ((self.tr("Папка этого проекта"), here),
                                 (self.tr("Другие папки") if here else self.tr("Все папки"), others)):
                if chats:
                    self._add_group(title, chats, chosen)
            self.tree.expandAll()
        self._filter()
        self.tree.setUpdatesEnabled(True)
        self.tree.verticalScrollBar().setValue(scroll)

    def _add_group(self, title: str, chats: list[AgentChat], chosen: str | None) -> None:
        group = QTreeWidgetItem(self.tree, [title])
        group.setFlags(Qt.ItemFlag.ItemIsEnabled)
        group.setFirstColumnSpanned(True)
        font = group.font(0)
        font.setBold(True)
        group.setFont(0, font)
        for chat in chats:
            name = chat.name or self.tr("Без имени")
            item = QTreeWidgetItem(group, [f"{name}\n{self._about(chat)}"])
            item.setData(0, _KEY, chat.chat_id)
            item.setToolTip(0, f"{name}\n{chat.folder}")
            button = QPushButton(self._label(chat), self.tree.viewport())
            button.setAutoDefault(False)
            button.setAccessibleName(f"{button.text()}: {name}")
            button.clicked.connect(lambda _checked=False, key=chat.chat_id: self._act(key))
            self.tree.setItemWidget(item, 1, button)
            if chat.chat_id == chosen:
                self.tree.setCurrentItem(item)

    def _about(self, chat: AgentChat) -> str:
        parts = [chat.program]
        if chat.program == CODEX:
            parts.append(_when(chat.changed))
        else:
            parts += [{"busy": self.tr("работает"), "waiting": self.tr("ждёт вас")}.get(
                          chat.state, self.tr("свободен")),
                      self.tr("подключён к Screph") if chat.chat_id in self._connected else
                      self.tr("не подключён к Screph")]
        return " · ".join(filter(None, (*parts, Path(chat.folder).name)))

    def _command(self, chat: AgentChat) -> str:
        return WRITE if chat.chat_id in self._connected else OPEN if chat.program == CODEX else CONNECT

    def _label(self, chat: AgentChat) -> str:
        return {WRITE: self.tr("Написать"), OPEN: self.tr("Открыть в Codex"),
                CONNECT: self.tr("Настроить подключение…")}[self._command(chat)]

    def _filter(self) -> None:
        words, program = self.search.text().casefold().split(), self.program.currentData()
        chats = {chat.chat_id: chat for chat in self._chats}
        shown = 0
        for number in range(self.tree.topLevelItemCount()):
            group, there = self.tree.topLevelItem(number), 0
            for place in range(group.childCount()):
                item = group.child(place)
                chat = chats[item.data(0, _KEY)]
                text = f"{item.text(0)}\n{chat.folder}".casefold()
                fits = program in ("", chat.program) and all(word in text for word in words)
                item.setHidden(not fits)
                there += fits
            group.setHidden(not there)
            shown += there
        self._say(shown)

    def _say(self, shown: int = -1) -> None:
        lines = []
        if self.jobs.is_running:
            lines.append(self.tr("Читаю списки чатов…"))
        else:
            for program, code in self._problems.items():
                lines.append((self.tr("{program}: программа не найдена на этом компьютере.") if code == "not_installed"
                              else self.tr("{program}: список чатов прочитать не удалось.")).format(program=program))
            if not shown:
                lines.append(self.tr("Нет совпадений.") if self._chats else self.tr("Чатов нет."))
            if CLAUDE_CODE not in self._problems:
                lines.append(self.tr("Claude Code показывает только открытые чаты."))
        self.status.setText("\n".join(lines))
        self.status.setVisible(bool(lines))

    # -- the commands

    def _act(self, chat_id: str | None) -> None:
        chat = next((chat for chat in self._chats if chat.chat_id == chat_id), None)
        if chat is None:
            return  # the name of a group
        command = self._command(chat)
        if command == WRITE:
            self._roster.open_connected(self._connected[chat.chat_id], self._agents,
                                        lambda _number: self._agents.focus_field())
            self.accept()
        elif command == CONNECT:
            if (settings := settings_window()) is not None:
                settings.external_agent_connection_requested.emit()
        else:
            self._open_codex(chat.chat_id)

    def _open_codex(self, chat_id: str) -> None:
        from runtime.agent_hosts.codex.desktop import open_thread
        try:
            open_thread(chat_id)
        except (CodexRuntimeError, ValueError):
            logger.warning("agent.chats.codex_not_opened", exc_info=True)
            notifications.warning(self, self.windowTitle(), self.tr(
                "Чат не открылся. Проверьте, установлено ли приложение Codex."))

    # -- the language

    def retranslate_ui(self) -> None:
        self.setWindowTitle(self.tr("Чаты Codex и Claude Code"))
        self.search.setPlaceholderText(self.tr("Имя или папка"))
        self.search.setAccessibleName(self.tr("Поиск чата"))
        self.program.setItemText(0, self.tr("Все программы"))
        self.program.setAccessibleName(self.tr("Программа"))
        self.tree.setAccessibleName(self.tr("Чаты Codex и Claude Code"))
        self.buttons.button(QDialogButtonBox.StandardButton.Close).setText(self.tr("Закрыть"))
        self._fill()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()


def _when(moment: datetime) -> str:
    local = moment.astimezone()
    return clock(moment) if local.year == datetime.now().year else local.strftime("%d.%m.%Y")


def _leads_to(folder: str, project: str) -> bool:
    """The chat works in the folder of the project or over it; the home folder and a disk are over everything."""
    if not folder or not project:
        return False
    place, file = Path(folder), Path(project)
    return file.is_relative_to(place) and place != Path(place.anchor) and not Path.home().is_relative_to(place)


__all__ = ["OwnChatsWindow", "read_chats"]
