"""Ask which Selector window takes the snip when the rule cannot tell.

Shown by the instance that decides for all running instances. Each row names
the project open in a window, its timeline, when the window was last used and
the agent that works in it through MCP.
"""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QEvent, Qt, Signal
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QLabel, QListWidget, QListWidgetItem, QVBoxLayout,
)

from .snip_routing import SnipWindowState


def window_title_text(state: SnipWindowState) -> str:
    name = state.project or QCoreApplication.translate("SnipWindowChooser", "Несохранённый проект")
    return f"{name} — {state.project_location}" if state.project_location else name


def _timeline_text(state: SnipWindowState) -> str:
    if state.frame_count <= 0:
        return QCoreApplication.translate("SnipWindowChooser", "Таймлайн пуст: снимок станет первым кадром")
    if state.cursor_accent == "gap" and state.cursor_gap is not None:
        if state.cursor_gap >= state.frame_count:
            return QCoreApplication.translate(
                "SnipWindowChooser", "Кадров: {count}, выбрана граница после последнего кадра").format(
                    count=state.frame_count)
        return QCoreApplication.translate(
            "SnipWindowChooser", "Кадров: {count}, выбрана граница перед кадром {frame}").format(
                count=state.frame_count, frame=state.cursor_gap + 1)
    if state.current_frame is not None:
        return QCoreApplication.translate("SnipWindowChooser", "Кадров: {count}, выбран кадр {frame}").format(
            count=state.frame_count, frame=state.current_frame + 1)
    return QCoreApplication.translate("SnipWindowChooser", "Кадров: {count}").format(count=state.frame_count)


def _use_text(state: SnipWindowState) -> str:
    if state.active:
        return QCoreApplication.translate("SnipWindowChooser", "окно в работе сейчас")
    if state.seconds_since_use is None:
        return QCoreApplication.translate("SnipWindowChooser", "окно не использовалось")
    if state.seconds_since_use < 90:
        return QCoreApplication.translate("SnipWindowChooser", "использовалось {seconds} с назад").format(
            seconds=int(state.seconds_since_use))
    return QCoreApplication.translate("SnipWindowChooser", "использовалось {minutes} мин назад").format(
        minutes=int(state.seconds_since_use // 60))


def window_detail_lines(state: SnipWindowState) -> list[str]:
    """Timeline and last use, the agent that works in the window, and the process."""
    lines = [f"{_timeline_text(state)}; {_use_text(state)}"]
    if state.agent_in_use:
        names = ", ".join(state.agent_clients) or QCoreApplication.translate(
            "SnipWindowChooser", "имя не сообщено")
        agent = QCoreApplication.translate("SnipWindowChooser", "Агент через MCP: {names}").format(names=names)
        if state.agent_objectives:
            agent += " — " + "; ".join(state.agent_objectives)
        lines.append(agent)
    lines.append(QCoreApplication.translate("SnipWindowChooser", "Процесс {pid}").format(pid=state.pid))
    return lines


class SnipWindowChooser(QDialog):
    """A short list of open Selector windows: a click, a digit or Enter picks one at once.

    There is no confirming button: picking a window is the whole answer, and
    the pick of the screen region starts right after it.
    """

    chosen = Signal(object)  # the picked SnipWindowState, or None for a cancel

    def __init__(self, candidates, preferred: SnipWindowState | None = None, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("snipWindowChooser")
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.candidates = tuple(candidates)
        self._answered = False
        self.prompt = QLabel(self)
        self.prompt.setObjectName("snipWindowPrompt")
        self.prompt.setWordWrap(True)
        self.list = QListWidget(self)
        self.list.setObjectName("snipWindowList")
        self.list.setWordWrap(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setMouseTracking(True)  # the row under the pointer is highlighted: one click picks it
        self.list.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        self.list.itemClicked.connect(self._pick_item)
        # The list would take a digit for a search by text and pass Enter on to the dialog.
        self.list.installEventFilter(self)
        self.buttons = QDialogButtonBox(self)
        self.cancel_button = self.buttons.addButton("", QDialogButtonBox.ButtonRole.RejectRole)
        self.cancel_button.setObjectName("snipWindowCancel")
        # Enter belongs to the highlighted window, never to Cancel.
        self.cancel_button.setAutoDefault(False)
        self.cancel_button.setDefault(False)
        self.buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(self.prompt)
        layout.addWidget(self.list, 1)
        layout.addWidget(self.buttons)
        self.retranslate_ui()
        self.list.setCurrentRow(self.candidates.index(preferred) if preferred in self.candidates else 0)
        self.list.setFocus(Qt.FocusReason.OtherFocusReason)
        self.resize(560, min(520, 150 + 76 * len(self.candidates)))

    def retranslate_ui(self) -> None:
        self.setWindowTitle(self.tr("Куда отправить снимок экрана"))
        self.prompt.setText(self.tr(
            "Открыто несколько окон Screph. Щёлкните окно, на таймлайн которого попадёт снимок: "
            "выбор снимка начнётся сразу. С клавиатуры — цифра или Enter. Esc отменяет снимок."))
        self.cancel_button.setText(self.tr("Отмена"))
        current = self.list.currentRow()
        self.list.clear()
        for index, state in enumerate(self.candidates, start=1):
            prefix = f"{index}. " if index <= 9 else ""
            item = QListWidgetItem(
                "\n".join([prefix + window_title_text(state), *window_detail_lines(state)]), self.list)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, window_title_text(state))
        self.list.setCurrentRow(max(0, current))

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def _pick_item(self, item) -> None:
        self.list.setCurrentItem(item)
        self.accept()

    def _pick_by_key(self, event) -> bool:
        blocked = event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)
        if blocked:
            return False
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.accept()
            return True
        digit = event.key() - Qt.Key.Key_1
        if not 0 <= digit < min(9, len(self.candidates)):
            return False
        self.list.setCurrentRow(digit)
        self.accept()
        return True

    def eventFilter(self, watched, event) -> bool:
        if watched is self.list and event.type() == QEvent.Type.KeyPress and self._pick_by_key(event):
            return True
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event) -> None:
        if not self._pick_by_key(event):
            super().keyPressEvent(event)

    def _answer(self, state) -> None:
        if not self._answered:
            self._answered = True
            self.chosen.emit(state)

    def accept(self) -> None:
        if self._answered:
            return
        row = self.list.currentRow()
        self._answer(self.candidates[row] if 0 <= row < len(self.candidates) else None)
        super().accept()

    def reject(self) -> None:
        self._answer(None)
        super().reject()


__all__ = ["SnipWindowChooser", "window_detail_lines", "window_title_text"]
