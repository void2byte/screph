"""The stop of all agents in Qt windows: its signal, its row, its button and its shortcut.

``runtime.agent_hosts.general_stop`` owns the stop itself. Every process with agent windows,
Screph as well as Screph Code, uses this module.
"""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QToolButton, QWidget
from shiboken6 import isValid

from runtime.agent_hosts.general_stop import GeneralStop, general_stop
from ui_common.icons import themed_icon

LOOK_INTERVAL_MS = 1000  # another program with the same data folder gives no signal, only its file
STOP_KEYS = ("Ctrl+Alt+Pause", "Ctrl+Alt+Cancel")  # Windows turns Pause into Cancel while Ctrl is held


class AgentsStopPort(QObject):
    """Says in the GUI thread that the agents were stopped, allowed to go on, or that a command failed."""

    changed = Signal()
    _told = Signal()

    def __init__(self, stop: GeneralStop) -> None:
        super().__init__(QCoreApplication.instance())
        self._stop = stop
        self._seen = (stop.active(), stop.error)
        self._told.connect(self._look, Qt.ConnectionType.QueuedConnection)
        stop.subscribe(self._tell)
        self._timer = QTimer(self)
        self._timer.setInterval(LOOK_INTERVAL_MS)
        self._timer.timeout.connect(self._look)
        self._timer.start()

    def _tell(self) -> None:
        if isValid(self):  # The keys are still observed while the application ends.
            self._told.emit()

    @Slot()
    def _look(self) -> None:
        state = (self._stop.active(), self._stop.error)
        if state != self._seen:
            self._seen = state
            self.changed.emit()


_port: AgentsStopPort | None = None


def agents_stop_port() -> AgentsStopPort:
    global _port
    if _port is None or not isValid(_port):
        _port = AgentsStopPort(general_stop())
    return _port


class AgentsStoppedRow(QWidget):
    """Shown in every agent window while the agents are stopped, with the button that lets them go on."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("agentsStoppedRow")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 0, 0, 0)
        self.label, self.button = QLabel(self), QPushButton(self)
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setWordWrap(True)
        self.button.setObjectName("agentsAllowButton")
        self.button.clicked.connect(lambda: general_stop().release())
        layout.addWidget(self.label, 1)
        layout.addWidget(self.button)
        agents_stop_port().changed.connect(self.refresh)
        self.refresh()

    @Slot()
    def refresh(self) -> None:
        stop = general_stop()
        text = self.tr("Все агенты остановлены. Сообщения ждут.")
        if stop.error:
            text += " " + (self.tr(
                "Записать остановку на диск не удалось: {reason}. Она действует только в этой программе "
                "и до её закрытия.") if stop.unwritten else self.tr(
                "Снять остановку не удалось: {reason}.")).format(reason=stop.error)
        self.label.setText(text)
        self.button.setText(self.tr("Разрешить продолжить"))
        self.setVisible(stop.active())

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.refresh()


class StopAllAgentsButton(QToolButton):
    """Stands in the header of an agent window until the agents are stopped.

    With ``lifts`` it stays then, needed before or not, and lets them go on.
    """

    def __init__(self, parent: QWidget, *, lifts: bool = False) -> None:
        super().__init__(parent)
        self._lifts, self._needed, self._narrow = lifts, True, False
        self.setObjectName("stopAllAgentsButton")
        self.setAutoRaise(True)
        self.clicked.connect(self._command)
        agents_stop_port().changed.connect(self.refresh)
        self.refresh()

    def set_needed(self, needed: bool) -> None:
        """False while nobody works or another button of the same window does this."""
        self._needed = needed
        self.refresh()

    def set_narrow(self, narrow: bool) -> None:
        """Only its icon in a narrow header."""
        self._narrow = narrow
        self.setIcon(themed_icon("stop", "danger") if narrow else QIcon())
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly if narrow else Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.refresh()

    @Slot()
    def _command(self) -> None:
        # The words on the button are what the person has chosen, whatever another program did since.
        if self._offers_release:
            general_stop().release()
        else:
            general_stop().stop()

    @Slot()
    def refresh(self) -> None:
        stopped = general_stop().active()
        self._offers_release = stopped and self._lifts
        self.setText(self.tr("Разрешить продолжить") if self._offers_release else self.tr("Остановить всех"))
        hint = "" if self._offers_release else stop_all_hint()
        self.setToolTip(f"{self.text()}. {hint}" if self._narrow else hint)
        self.setAccessibleName(self.text())
        self.setVisible(self._offers_release or self._needed and not stopped)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.refresh()


def stop_all_hint() -> str:
    return QCoreApplication.translate(
        "StopAllAgentsButton",
        "Все агенты перестанут менять проекты, пока вы не разрешите продолжить. "
        "Начатая правка завершится целиком. Сочетание: {keys}.").format(keys=STOP_KEYS[0])


def watch_stop_keys(window: QWidget) -> None:
    """The emergency keys stop the agents from any window of the program, input control or not."""
    shortcut = QShortcut(window)
    shortcut.setObjectName("stopAllAgentsShortcut")
    shortcut.setKeys([QKeySequence(keys) for keys in STOP_KEYS])
    shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
    # Every visible window of the program has this shortcut, so Qt calls a press ambiguous.
    for pressed in (shortcut.activated, shortcut.activatedAmbiguously):
        pressed.connect(lambda: general_stop().stop())


__all__ = ["STOP_KEYS", "AgentsStopPort", "AgentsStoppedRow", "StopAllAgentsButton", "agents_stop_port",
           "stop_all_hint", "watch_stop_keys"]
