"""A row of tabs over the chat in the panel: the dialogues of the agents which are here now."""

from __future__ import annotations

from collections import Counter
import logging

from PySide6.QtCore import QPointF, QSignalBlocker, QSize, Qt, QTimer, Slot
from PySide6.QtGui import QIcon, QPixmap, QPainter
from PySide6.QtWidgets import QTabBar

from ai_agent.conversations.coordination import conversation_coordinator
from ui_common.agent_sign import draw_sign

from .agent_messages import agent_messages
from .agent_roster import AWAY, SCREPH, AgentRoster, AgentRow, agent_roster, dialogue_key
from .companion_agent import connected_agent, row_sign

logger = logging.getLogger(__name__)

_SIGN = QSize(18, 18)
_WIDEST = 170


class AgentTabs(QTabBar):
    """One chat, several dialogues: a tab opens a dialogue as its row in the list «Агенты» does."""

    def __init__(self, window, roster: AgentRoster | None = None) -> None:
        super().__init__(window)
        self.setObjectName("agentTabs")
        self._window, self._roster, self._keys, self._wanted = window, roster or agent_roster(), [], ""
        self.setDocumentMode(True)
        self.setDrawBase(False)
        self.setExpanding(False)
        self.setUsesScrollButtons(False)
        self.setElideMode(Qt.TextElideMode.ElideRight)
        self.setIconSize(_SIGN)
        self.hide()
        self._chosen = QTimer(self)  # opening changes the tabs, so the click has to end first
        self._chosen.setSingleShot(True)
        self._chosen.setInterval(0)
        self._chosen.timeout.connect(self._open)
        self.currentChanged.connect(self._choose)
        self._roster.changed.connect(self.refresh)
        conversation_coordinator().dialogues_changed.connect(self.refresh, Qt.ConnectionType.QueuedConnection)

    def tabSizeHint(self, index: int) -> QSize:
        size = super().tabSizeHint(index)
        return QSize(min(size.width(), _WIDEST), size.height())

    @Slot()
    def refresh(self) -> None:
        """A tab keeps its place while its agent is here. The dialogue on the screen always has one."""
        shown = dialogue_key(*self._window.conversations.shown)
        rows = {row.key: row for row in self._roster.rows if self._here(row) or row.key == shown}
        keys = [key for key in self._keys if key in rows or key == shown]
        keys += [key for key in (*rows, shown) if key not in keys]
        names = Counter(row.name for row in rows.values())
        with QSignalBlocker(self):
            for index in reversed([index for index, key in enumerate(self._keys) if key not in keys]):
                self.removeTab(index)
            while self.count() < len(keys):
                self.addTab("")
            self._keys = keys
            for index, key in enumerate(keys):
                self._write(index, rows.get(key), names)
            self.setCurrentIndex(keys.index(shown))
        self.setVisible(self._window.docked and len(keys) > 1)

    @staticmethod
    def _here(row: AgentRow) -> bool:
        if row.parent or row.group == AWAY:
            return False
        if row.key.startswith(f"{SCREPH}:"):
            return True
        agent = connected_agent(agent_messages(), row.key)
        return agent is not None and bool(agent.conversation_id)

    def _write(self, index: int, row: AgentRow | None, names: Counter) -> None:
        if row is None:  # a quiet dialogue, it stands in the list among the earlier ones
            text = hint = self._window.views.title_label.text()
        else:
            text, hint = row.subject if names[row.name] > 1 and row.subject else row.name, row.hint
        self.setTabText(index, text.replace("&", "&&"))
        self.setTabToolTip(index, hint)
        self.setAccessibleTabName(index, hint.replace("\n", ". "))
        self.setTabIcon(index, self._icon(row_sign(row)))

    def _icon(self, sign: str) -> QIcon:
        if sign in ("", "away"):
            return QIcon()
        ratio = self.devicePixelRatioF()
        picture = QPixmap(_SIGN * ratio)
        picture.setDevicePixelRatio(ratio)
        picture.fill(Qt.GlobalColor.transparent)
        painter = QPainter(picture)
        draw_sign(painter, QPointF(_SIGN.width() / 2, _SIGN.height() / 2), sign, self.palette())
        painter.end()
        return QIcon(picture)

    @Slot(int)
    def _choose(self, index: int) -> None:
        self._wanted = self._keys[index]  # the tabs may be written anew before the timer comes
        self._chosen.start()

    @Slot()
    def _open(self) -> None:
        key = self._wanted
        row = next((row for row in self._roster.rows if row.key == key), None)
        if row is not None and key != dialogue_key(*self._window.conversations.shown):
            try:
                row.open(self._window)
            except (LookupError, OSError, RuntimeError, ValueError):  # the agent has gone meanwhile
                logger.exception("agent.tabs.open_failed")
        self._roster.schedule()
        self.refresh()  # a dialogue which has not opened gives the mark back to the one on the screen


__all__ = ["AgentTabs"]
