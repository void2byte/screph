"""The chats a person already has in Codex and Claude Code: find one and connect it to Screph."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout)

from runtime.agent_hosts.chats import CLAUDE_CODE, CODEX, AgentChat
from ui_common.agent_dialogs import mark_human_only

from .agent_roster import AgentRoster
from .chat_connector import EARLIER, HERE, NEVER, OTHERS, ChatConnector, chat_connector, chat_groups
from .message_captions import day_or_time

_KEY = Qt.ItemDataRole.UserRole


class OwnChatsWindow(QDialog):
    """The lists are read when the person opens the window. ``agents`` is the window «Агенты»."""

    def __init__(self, agents, settings_manager, roster: AgentRoster, *,
                 connector: ChatConnector | None = None) -> None:
        super().__init__(agents.window())
        self.setObjectName("ownChatsWindow")
        # The names of private chats are for the person: an agent does not go through them.
        mark_human_only(self)
        self._agents, self._settings, self._roster = agents, settings_manager, roster
        self._connector = connector or chat_connector()
        self._chats: dict[str, AgentChat] = {}
        self._known: dict[str, object] = {}  # the agents which have a dialogue in this project, by their chat
        self._connector.changed.connect(self._have)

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
        self._connector.refresh(self._settings, again=True)
        self._fill()

    def _have(self) -> None:
        if self.isVisible():
            self._fill()

    # -- the rows

    def _agents_changed(self) -> None:
        if self.isVisible() and {key: agent.state != "away" for key, agent in self._roster.known_chats().items()
                                 } != {key: self._there(key) for key in self._known}:
            self._fill()

    def _there(self, chat_id: str) -> bool:
        return chat_id in self._known and self._known[chat_id].state != "away"

    def _fill(self) -> None:
        self._known = self._roster.known_chats()
        groups = chat_groups(self._connector.chats, self._known, self._connector.project_path)
        self._chats = {chat.chat_id: chat for chats in groups.values() for chat in chats}
        current = self.tree.currentItem()
        chosen = current.data(0, _KEY) if current is not None else None
        scroll = self.tree.verticalScrollBar().value()
        titles = {EARLIER: self.tr("Подключались к этому проекту"), HERE: self.tr("Папка этого проекта"),
                  OTHERS: self.tr("Другие чаты")}
        self.tree.setUpdatesEnabled(False)
        with QSignalBlocker(self.tree):
            self.tree.clear()
            for group, chats in groups.items():
                if chats:
                    self._add_group(titles[group], chats, chosen)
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
            if chat.chat_id in self._known:
                item.setFont(0, font)
            button = QPushButton(self.tr("Написать") if self._there(chat.chat_id) else self.tr("Подключить"),
                                 self.tree.viewport())
            button.setAutoDefault(False)
            button.setAccessibleName(f"{button.text()}: {name}")
            button.clicked.connect(lambda _checked=False, key=chat.chat_id: self._act(key))
            self.tree.setItemWidget(item, 1, button)
            if chat.chat_id == chosen:
                self.tree.setCurrentItem(item)

    def _about(self, chat: AgentChat) -> str:
        parts = [chat.program]
        if self._there(chat.chat_id):
            parts.append(self.tr("на связи"))
        elif chat.process:
            parts.append({"busy": self.tr("открыт, работает"), "waiting": self.tr("открыт, ждёт вас")}.get(
                chat.state, self.tr("открыт")))
        elif chat.changed != NEVER:
            parts.append(day_or_time(chat.changed))
        return " · ".join(filter(None, (*parts, Path(chat.folder).name)))

    def _filter(self) -> None:
        words, program = self.search.text().casefold().split(), self.program.currentData()
        shown = 0
        for number in range(self.tree.topLevelItemCount()):
            group, there = self.tree.topLevelItem(number), 0
            for place in range(group.childCount()):
                item = group.child(place)
                chat = self._chats[item.data(0, _KEY)]
                text = f"{item.text(0)}\n{chat.folder}".casefold()
                fits = program in ("", chat.program) and all(word in text for word in words)
                item.setHidden(not fits)
                there += fits
            group.setHidden(not there)
            shown += there
        self._say(shown)

    def _say(self, shown: int = -1) -> None:
        lines = []
        if self._connector.reading:
            lines.append(self.tr("Читаю списки чатов…"))
        else:
            for program, code in self._connector.problems.items():
                lines.append((self.tr("{program}: программа не найдена на этом компьютере.") if code == "not_installed"
                              else self.tr("{program}: список чатов прочитать не удалось.")).format(program=program))
            if not shown:
                lines.append(self.tr("Нет совпадений.") if self._chats else self.tr("Чатов нет."))
            if CLAUDE_CODE not in self._connector.problems:
                lines.append(self.tr("Закрытый чат Claude Code виден здесь, если он уже подключался к этому проекту."))
        self.status.setText("\n".join(lines))
        self.status.setVisible(bool(lines))

    # -- the commands

    def _act(self, chat_id: str | None) -> None:
        chat = self._chats.get(chat_id)
        if chat is None:
            return  # the name of a group
        known = self._known.get(chat_id)
        if self._there(chat_id):
            self._roster.open_connected(known, self._agents, lambda _number: self._agents.focus_field())
        else:
            self._connector.connect_chat(self._agents, self._settings, chat, known)
        self.accept()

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


def show_own_chats(agents, settings_manager, roster: AgentRoster, connector: ChatConnector | None = None) -> None:
    """The one window of this window «Агенты»."""
    window = next((window for window in agents.window().findChildren(OwnChatsWindow) if window._agents is agents),
                  None) or OwnChatsWindow(agents, settings_manager, roster, connector=connector)
    window.present()


__all__ = ["OwnChatsWindow", "show_own_chats"]
