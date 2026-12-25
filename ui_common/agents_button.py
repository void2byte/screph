"""The button «Агенты», the same in the markup window, in the settings and in Screph Code.

The program where the agents work publishes their summary and the function that opens their window.
Screph Code gets both from the markup window it was opened from; it tells back what its own chat does.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QSize, Qt, Signal
from PySide6.QtGui import QFont, QFontMetrics
from PySide6.QtWidgets import QSizePolicy, QToolButton, QWidget
from shiboken6 import isValid

from runtime.agent_hosts.general_stop import general_stop
from ui_common import notifications
from ui_common.agents_stop import agents_stop_port


@dataclass(frozen=True)
class AgentsSummary:
    caption: str
    hint: str = ""
    attention: bool = False  # somebody waits for the person


@dataclass(frozen=True)
class CodeAgent:
    """What the chat of one Screph Code window does."""

    state: str  # free, working or question
    detail: str = ""
    show: Callable[[], object] | None = field(default=None, compare=False)


class AgentsPort(QObject):
    """One per program, for the GUI thread."""

    changed = Signal()  # ``summary`` or ``opener``
    code_changed = Signal()

    def __init__(self) -> None:
        super().__init__(QCoreApplication.instance())
        self.summary: AgentsSummary | None = None
        self.opener: Callable[[QWidget], object] | None = None
        self.code: dict[str, CodeAgent] = {}

    def publish(self, summary: AgentsSummary | None, opener: Callable[[QWidget], object] | None) -> None:
        """``opener`` returns None when there is nowhere to show the window «Агенты»."""
        changed = summary != self.summary or (opener is None) != (self.opener is None)
        self.summary, self.opener = summary, opener
        if changed:
            self.changed.emit()

    def tell_code(self, key: str, agent: CodeAgent | None) -> None:
        """``None`` when the window is gone."""
        if self.code.get(key) == agent:
            return
        if agent is None:
            del self.code[key]
        else:
            self.code[key] = agent
        self.code_changed.emit()


_port: AgentsPort | None = None


def agents_port() -> AgentsPort:
    global _port
    if _port is None or not isValid(_port):
        _port = AgentsPort()
    return _port


# Palette roles keep the frame readable in light and dark themes.
_STYLE = (
    "QToolButton#agentsButton {{ font-weight: 600; padding: 2px 7px; border: 1px solid {border};"
    " border-radius: 4px; background: {background}; color: {text}; }}"
    " QToolButton#agentsButton:hover, QToolButton#agentsButton:focus {{ border-color: palette({edge}); }}"
    " QToolButton#agentsButton:pressed {{ border-color: palette({edge}); background: palette({pressed}); }}"
)
_CALM = _STYLE.format(border="palette(mid)", background="transparent", text="palette(window-text)",
                      edge="highlight", pressed="midlight")
_WAITS = _STYLE.format(border="palette(highlight)", background="palette(highlight)",
                       text="palette(highlighted-text)", edge="window-text", pressed="highlight")


class AgentsButton(QToolButton):
    """Its width stays the same whatever the agents do; a longer name is cut, the hint has all of it."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("agentsButton")
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.clicked.connect(self._open)
        agents_port().changed.connect(self.refresh)
        agents_stop_port().changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        port = agents_port()
        summary = port.summary or AgentsSummary(
            self.tr("Агенты остановлены") if general_stop().active() else self.tr("Агенты"))
        style = _WAITS if summary.attention else _CALM
        if self.styleSheet() != style:
            self.setStyleSheet(style)
        metrics = self._metrics()
        self.setText(metrics.elidedText(summary.caption, Qt.TextElideMode.ElideRight, self._text_width(metrics)))
        self.setAccessibleName(summary.caption)
        hint = summary.hint or (self.tr("Открыть окно «Агенты»") if port.opener else self._no_window())
        self.setToolTip(f"{summary.caption}\n{hint}" if hint != summary.caption else hint)

    def _open(self) -> None:
        opener = agents_port().opener
        if opener is None or opener(self.window()) is None:
            notifications.information(self, self.tr("Агенты"), self._no_window())

    def _no_window(self) -> str:
        return self.tr("Окно «Агенты» есть в программе Screph. Кнопка откроет его, когда Screph Code открыт "
                       "из окна разметки с сохранённым проектом.")

    def _metrics(self) -> QFontMetrics:
        font = QFont(self.font())
        font.setWeight(QFont.Weight.DemiBold)
        return QFontMetrics(font)

    def _text_width(self, metrics: QFontMetrics) -> int:
        return max(metrics.horizontalAdvance(text) for text in (
            self.tr("Агенты остановлены"), self.tr("{agent} работает").format(agent="Claude Code"),
            self.tr("Ждут вас: {count}").format(count=99), self.tr("Работают: {count}").format(count=99)))

    def sizeHint(self) -> QSize:
        metrics = self._metrics()
        return QSize(self._text_width(metrics) + 18, metrics.height() + 8)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.Type.LanguageChange, QEvent.Type.FontChange):
            self.updateGeometry()
            self.refresh()


__all__ = ["AgentsButton", "AgentsPort", "AgentsSummary", "CodeAgent", "agents_port"]
