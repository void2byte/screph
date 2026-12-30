"""The dialogues of an agent window: those who work now and the earlier ones in one list."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
import logging

from PySide6.QtCore import QEvent, QPoint, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QActionGroup
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QMenu, QPushButton, QSizePolicy, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget)

from ai_agent.action_display_modes import action_display_mode_description, action_display_mode_label
from ai_agent.external.activity import external_agent_activity
from ai_agent.settings_access import AIAgentSettingsAccess
from ai_agent.settings_schema import ACTION_DISPLAY_MODES
from ui_common import notifications
from ui_common.agent_chat.controls import ChatIconButton, ChatMenuButton
from ui_common.agents_stop import StopAllAgentsButton
from ui_common.icons import themed_icon

from .agent_roster import RESUME, SETTINGS, STOP, WAITS, WORKS, AgentRoster, AgentRow, agent_roster, dialogue_key
from .dialogue_rows import ARCHIVE, EARLIER, FOLDABLE, FOUND, PICTURES, history_rows, merged
from .screph_dialogues import open_agent_settings, settings_window

logger = logging.getLogger(__name__)

_KEY = Qt.ItemDataRole.UserRole
_GROUP = Qt.ItemDataRole.UserRole + 1  # of a heading which folds its rows
_GLYPHS = {STOP: "stop", RESUME: "play", SETTINGS: "settings"}
_AIM_MS = 3000  # a pointer left on the list for longer does not hold the rows


class _Tree(QTreeWidget):
    """The arrows go over the names of the groups."""

    def moveCursor(self, action, modifiers):
        index = super().moveCursor(action, modifiers)
        up = action in (self.CursorAction.MoveUp, self.CursorAction.MovePageUp, self.CursorAction.MovePrevious)
        while index.isValid() and not index.flags() & Qt.ItemFlag.ItemIsSelectable:
            index = self.indexAbove(index) if up else self.indexBelow(index)
        return index if index.isValid() else self.currentIndex()


class AgentList(QWidget):
    """Shows ``AgentRoster.rows`` with the history and gives commands to them; it decides nothing itself.

    A window about one subject has no other agents in it: its list is the history of this subject.
    ``header`` takes the buttons of the column.
    """

    dialogue_opened = Signal()
    someone_works = Signal()  # or not any more, see ``agents_work``

    def __init__(self, window, settings_manager, roster: AgentRoster | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("agentList")
        self._window = window
        self._settings = settings_manager
        self._roster = roster or agent_roster()
        self._history: tuple[AgentRow, ...] = ()
        self._found = self._clicked = self.agents_work = False
        self._rows: tuple[AgentRow, ...] = ()
        self._unfolded: set[str] = set()
        self._items: dict[str, QTreeWidgetItem] = {}
        self._order: tuple = ()
        self._shown = self._chosen_key = ""
        self._chosen = QTimer(self)  # opening changes the rows, so the click has to end first
        self._chosen.setSingleShot(True)
        self._chosen.setInterval(0)
        self._chosen.timeout.connect(self._open_chosen)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.header = QHBoxLayout()
        self.header.setSpacing(4)
        self.header.setProperty("screph_keep_spread_row", True)
        self.title = QLabel(self)
        self.title.setStyleSheet("font-weight: 600; color: palette(window-text);")
        self.header.addWidget(self.title, 1)
        self.menu_button = ChatMenuButton(self, glyph="more")
        self.menu_button.setObjectName("agentListMenu")
        self.header.addWidget(self.menu_button)
        layout.addLayout(self.header)
        self._build_menu()
        self.menu_button.setVisible(window.is_general)

        self.tree = _Tree(self)
        self.tree.setObjectName("agentListRows")
        self.tree.setColumnCount(2)
        self.tree.setHeaderHidden(True)
        self.tree.setRootIsDecorated(False)
        self.tree.setItemsExpandable(False)
        self.tree.setExpandsOnDoubleClick(False)
        self.tree.setIndentation(10)
        self.tree.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.tree.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.header().setMinimumSectionSize(1)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.setStyleSheet(
            "QTreeWidget { border: none; background: transparent; outline: 0; }"
            "QTreeWidget::item { padding: 5px 2px; }"
            "QTreeWidget::item:hover { background: palette(alternate-base); }"
            "QTreeWidget::item:selected { background: palette(base); color: palette(text); }"
            "QTreeWidget::branch { background: transparent; }")
        self.tree.itemClicked.connect(lambda item, _column: self._choose(item, clicked=True))
        self.tree.itemActivated.connect(lambda item, _column: self._choose(item))
        self.tree.customContextMenuRequested.connect(self._show_commands)
        self._aim = QTimer(self)  # goes while the person moves the pointer over the rows
        self._aim.setSingleShot(True)
        self._aim.setInterval(_AIM_MS)
        self._aim.timeout.connect(self.refresh)
        self.tree.viewport().setMouseTracking(True)
        self.tree.viewport().installEventFilter(self)
        self.status = QLabel(self)
        self.status.setObjectName("agentListStatus")
        self.status.setWordWrap(True)
        self.status.hide()
        layout.addWidget(self.status)
        layout.addWidget(self.tree, 1)

        self.footer = QWidget(self)
        below = QVBoxLayout(self.footer)
        below.setContentsMargins(0, 0, 0, 0)
        below.setSpacing(4)
        self.new_button = QPushButton(themed_icon("plus"), "", self.footer)
        self.new_button.setObjectName("agentListNew")
        self.new_button.clicked.connect(self._begin)
        below.addWidget(self.new_button)
        self.stop_all = StopAllAgentsButton(self.footer, lifts=True)
        self.stop_all.setObjectName("agentListStopAll")
        self.stop_all.setAutoRaise(False)
        self.stop_all.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.stop_all.set_needed(False)
        below.addWidget(self.stop_all)
        layout.addWidget(self.footer)

        self._roster.changed.connect(self.refresh)
        self.retranslate_ui()

    # -- the rows

    def show_history(self, history: Sequence[Mapping], *, found: bool = False) -> None:
        """``history`` for ``dialogue_rows.history_rows``; ``found``: these dialogues alone, as a search has asked."""
        asked_for = found or self._found
        self._history, self._found = history_rows(history, found=found, general=self._window.is_general), found
        self.refresh(at_once=asked_for)

    def refresh(self, *, at_once: bool = False) -> None:
        """New texts stay in their rows; the rows move only when the agents do, and not while the person aims at one."""
        live = self._roster.rows
        if (works := any(row.group == WORKS for row in live)) != self.agents_work:
            self.agents_work = works
            self.stop_all.set_needed(works)
            self.someone_works.emit()
        others = live if self._window.is_general else ()
        self._rows = self._history if self._found else merged(others, self._history)
        self._unfold_dialogue()
        rows = [row for row in self._rows if row.group not in FOLDABLE or row.group in self._unfolded]
        folds = Counter(row.group for row in self._rows if row.group in FOLDABLE and not row.parent)
        order = (tuple(folds.items()), frozenset(self._unfolded), *(
            (row.group if not row.parent else "", row.parent, row.key, row.command) for row in rows))
        if order != self._order and (at_once or not (self._aim.isActive() or self._pointer_on_command())):
            self._rebuild(rows, order, folds)
        for row in rows:
            if (item := self._items.get(row.key)) is not None:
                self._write(item, row)
        self._follow_dialogue()

    def _pointer_on_command(self) -> bool:
        return any(button.underMouse() for button in self._commands())

    def _commands(self) -> list[ChatIconButton]:
        return [button for item in self._items.values() if (button := self.tree.itemWidget(item, 1)) is not None]

    def _rebuild(self, rows: Sequence[AgentRow], order: tuple, folds: Counter) -> None:
        current = self.tree.currentItem()
        current_key = (current.data(0, _KEY) or current.data(0, _GROUP)) if current is not None else ""
        focused = next((button.property("rowKey") for button in self._commands() if button.hasFocus()), "")
        scroll = self.tree.verticalScrollBar().value()
        self.tree.setUpdatesEnabled(False)
        with QSignalBlocker(self.tree):
            self.tree.clear()
            self._items, self._order = {}, order
            names = dict.fromkeys(row.group for row in rows if not row.parent and row.group not in FOLDABLE)
            groups = {name: self._group(name, folds[name]) for name in (*names, *folds)}
            for row in rows:
                parent = self._items.get(row.parent)
                item = self._items[row.key] = QTreeWidgetItem(parent or groups[row.group])
                item.setData(0, _KEY, row.key)
                item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                if row.command:
                    self._add_command(item, row)
            self.tree.expandAll()
            if (current := self._items.get(current_key) or groups.get(current_key)) is not None:
                self.tree.setCurrentItem(current)
            else:
                self._shown = ""
        self.tree.setUpdatesEnabled(True)
        self.tree.doItemsLayout()
        self.tree.verticalScrollBar().setValue(scroll)
        if focused:
            next((button for button in self._commands() if button.property("rowKey") == focused), self.tree).setFocus()

    def _group(self, group: str, count: int) -> QTreeWidgetItem:
        """``count``: of the dialogues in a group which opens by a click on its name."""
        text = {
            WAITS: self.tr("Ждут вас"), WORKS: self.tr("Работают"), EARLIER: self.tr("Раньше"),
            FOUND: self.tr("Найдено"),
            PICTURES: self.tr("Обработка изображений: {count}"), ARCHIVE: self.tr("Архив: {count}")}[group]
        item = QTreeWidgetItem(self.tree, [text.format(count=count)])
        item.setFlags(Qt.ItemFlag.ItemIsEnabled)
        item.setFirstColumnSpanned(True)
        if group in FOLDABLE:
            open_now = group in self._unfolded
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            item.setData(0, _GROUP, group)
            item.setText(0, f"{'▾' if open_now else '▸'} {item.text(0)}")
            item.setData(0, Qt.ItemDataRole.AccessibleTextRole, "{}, {}".format(
                text.format(count=count), self.tr("развёрнуто") if open_now else self.tr("свёрнуто")))
        font = item.font(0)
        font.setBold(True)
        item.setFont(0, font)
        return item

    def _add_command(self, item: QTreeWidgetItem, row: AgentRow) -> None:
        button = ChatIconButton(_GLYPHS[row.command], self.tree.viewport())
        button.setObjectName(f"agentRow_{row.command}")
        button.setProperty("rowKey", row.key)
        button.setProperty("command", row.command)
        button.clicked.connect(lambda _checked=False, key=row.key, command=row.command: self._act(key, command))
        button.installEventFilter(self)
        self.tree.setItemWidget(item, 1, button)

    def _write(self, item: QTreeWidgetItem, row: AgentRow) -> None:
        detail = self.tr("новый ответ · {detail}").format(detail=row.detail) if row.new_answer else row.detail
        if row.subject and not row.parent and self._window.is_general:
            detail = " · ".join(filter(None, (row.program or row.name, detail)))
        text = f"{row.subject or row.title}\n{detail}"
        if item.text(0) != text or item.toolTip(0) != row.hint:
            item.setText(0, text)
            item.setToolTip(0, row.hint)
            item.setData(0, Qt.ItemDataRole.AccessibleTextRole, row.hint.replace("\n", ". "))
            font = item.font(0)
            font.setBold(row.new_answer)
            item.setFont(0, font)
        button = self.tree.itemWidget(item, 1)
        if button is not None and button.property("command") == row.command:
            label = self._command_label(row.command)
            button.set_label(label)
            button.setAccessibleName(f"{label}: {row.title}")

    def _command_label(self, command: str) -> str:
        return {STOP: self.tr("Остановить"), RESUME: self.tr("Продолжить"), SETTINGS: self.tr("Настроить…")}[command]

    def _follow_dialogue(self) -> None:
        """The row of the dialogue beside the list is selected, until the person moves along the list."""
        key = dialogue_key(*self._window.conversations.shown)
        if key != self._shown and key in self._items:
            self._shown = key
            self.tree.setCurrentItem(self._items[key])

    def _unfold_dialogue(self) -> None:
        """Its group opens with it, and the person may fold the group again."""
        key = dialogue_key(*self._window.conversations.shown)
        if key != self._shown and (row := self._row(key)) is not None and row.group in FOLDABLE:
            self._unfolded.add(row.group)

    # -- the commands

    def _row(self, key: str) -> AgentRow | None:
        return next((row for row in self._rows if row.key == key), None)

    def _choose(self, item: QTreeWidgetItem, *, clicked: bool = False) -> None:
        self._clicked = clicked
        if key := item.data(0, _KEY) or item.data(0, _GROUP):
            self._open(key)

    def _open(self, key: str) -> None:
        self._chosen_key = key
        self._chosen.start()

    def _open_chosen(self) -> None:
        if self._chosen_key in FOLDABLE:
            self._unfolded ^= {self._chosen_key}
            self.refresh(at_once=True)
            shown = self._items.get(dialogue_key(*self._window.conversations.shown))
            if shown is not None and self._clicked:  # the arrows go on from the heading
                self.tree.setCurrentItem(shown)
            return
        if (row := self._row(self._chosen_key)) is None:
            return
        self._shown = ""  # one dialogue may stay on screen while the person asked for another window
        self._run(lambda: row.open(self._window))
        self._roster.schedule()
        self.refresh()
        self.dialogue_opened.emit()

    def _act(self, key: str, command: str) -> None:
        row = self._row(key)
        if row is not None and row.command == command:  # the agent may have finished meanwhile
            self._run(row.act)
        self._roster.schedule()

    def _run(self, command) -> None:
        try:
            command()
        except (LookupError, OSError, RuntimeError, ValueError):
            logger.exception("agent.list.command_failed")
            notifications.warning(self, self.tr("Агенты"), self.tr(
                "Команда не выполнена: работа этого агента уже изменилась. Проверьте список и повторите."))

    def _show_commands(self, position: QPoint) -> None:
        item = self.tree.itemAt(position)
        row = self._row(item.data(0, _KEY)) if item is not None else None
        if row is None:
            return
        menu = QMenu(self)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        menu.addAction(self.tr("Открыть диалог")).triggered.connect(lambda: self._open(row.key))
        if row.command:
            menu.addAction(self._command_label(row.command)).triggered.connect(
                lambda: self._act(row.key, row.command))
        menu.popup(self.tree.viewport().mapToGlobal(position))

    def eventFilter(self, watched, event) -> bool:
        if event.type() in (QEvent.Type.Enter, QEvent.Type.MouseMove):
            self._aim.start()
        elif event.type() == QEvent.Type.Leave:
            self._aim.stop()
            QTimer.singleShot(0, self, self.refresh)  # the order that waited for the pointer
        return super().eventFilter(watched, event)

    def set_busy(self, busy: bool) -> None:
        """The work in this window goes on; the menu of a window with all agents says itself what is possible."""
        self.new_button.setEnabled(self._window.is_general or not busy)

    def _begin(self) -> None:
        if self._window.is_general:
            self._window.open_responders(self.new_button, begin=True)
        else:
            self._window.conversations.new()

    # -- the menu

    def _build_menu(self) -> None:
        menu = self.menu_button.menu()
        menu.setToolTipsVisible(True)
        self._modes = menu.addSection("")
        self._mode_group = QActionGroup(self)
        self.mode_actions = {}
        for mode in ACTION_DISPLAY_MODES:
            action = self.mode_actions[mode] = menu.addAction("")
            action.setCheckable(True)
            action.setData(mode)
            self._mode_group.addAction(action)
        self._mode_group.triggered.connect(self._choose_mode)
        self.interrupted = menu.addAction("")
        self.interrupted.setEnabled(False)
        menu.addSeparator()
        self.settings_action = menu.addAction("")
        self.settings_action.triggered.connect(lambda: open_agent_settings())
        self.practice_action = menu.addAction("")
        self.practice_action.triggered.connect(self._open_practice)
        menu.aboutToShow.connect(self._sync_menu)

    def _sync_menu(self) -> None:
        mode = AIAgentSettingsAccess(self._settings).action_display_mode()
        self.mode_actions[mode].setChecked(True)
        self.interrupted.setVisible(mode == "optimized")
        self.interrupted.setText(self.tr("Прервано показов: {count}").format(
            count=external_agent_activity().snapshot()["interrupted_presentations"]))
        self.settings_action.setEnabled(settings_window() is not None)

    def _choose_mode(self, action) -> None:
        if self._settings.set_setting("ai_agent.action_display_mode", str(action.data())) is False:
            logger.error("agent.list.display_mode_not_saved mode=%s", action.data())
            notifications.critical(self, self.tr("Ошибка агента"),
                                   self.tr("Не удалось сохранить режим визуализации действий агента."))
        else:
            self._roster.display_mode_changed.emit()

    def _open_practice(self) -> None:
        from .mcp_practice import open_mcp_practice

        open_mcp_practice(self.window(), self._settings)

    # -- the column

    def set_folded(self, folded: bool) -> None:
        """The fold button of the column stays."""
        for widget in (self.title, self.tree, self.footer):
            widget.setVisible(not folded)
        self.menu_button.setVisible(not folded and self._window.is_general)
        self.status.setVisible(not folded and bool(self.status.text()))

    def say(self, text: str) -> None:
        """Over the rows, when they are not what the person looks for."""
        self.status.setText(text)
        self.status.setVisible(bool(text) and not self.tree.isHidden())

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._roster.watch(self)
        self.refresh()

    def retranslate_ui(self) -> None:
        self.title.setText(self.tr("Диалоги"))
        self.tree.setAccessibleName(self.tr("Диалоги"))
        self.menu_button.set_label(self.tr("Настройки и показ действий"))
        self._modes.setText(self.tr("Визуализация действий агента"))
        for mode, action in self.mode_actions.items():
            action.setText(action_display_mode_label(mode))
            action.setToolTip(action_display_mode_description(mode))
        self.settings_action.setText(self.tr("Настройки агентов…"))
        self.practice_action.setText(self.tr("Схема: MCP и несколько агентов…"))
        self.new_button.setText(self.tr("Новый чат"))
        self.new_button.setToolTip(
            self.tr("С агентом Screph, Claude Code или Codex") if self._window.is_general else "")
        self._order = ()
        self._roster.schedule()
        self.refresh()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        elif event.type() == QEvent.Type.PaletteChange:
            self._order = ()
            self.refresh()


__all__ = ["AgentList"]
