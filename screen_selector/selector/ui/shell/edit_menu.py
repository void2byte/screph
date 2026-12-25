"""Clipboard, selection and deletion in the Edit menu, below Undo and Redo.

The commands act where the keyboard is: in the focused text field or on the
Canvas. Panels with a history or a Delete key of their own (CV graph, pipeline
steps, timeline) keep their commands; there the entries say where to click and
leave the Canvas alone. So they do while the image is under the project map.

Keys are shown as text and never registered: a second owner of Ctrl+C, Ctrl+D
or Delete makes the key ambiguous for those panels and takes it from text fields.
"""

from dataclasses import dataclass
from functools import partial
from typing import Callable

from PySide6.QtCore import QCoreApplication, QObject, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QLineEdit

from screen_selector.selector.ui.authoring.frames.context import selected_frames
from screen_selector.selector.ui.authoring.frames.contour import edit_vertex, edited_contour
from screen_selector.selector.ui.authoring.frames.menu import frame_commands

_KEYS = {"copy": "Ctrl+C", "paste": "Ctrl+V", "duplicate": "Ctrl+D", "select_all": "Ctrl+A",
         "delete": "Del"}


@dataclass(frozen=True)
class _Command:
    invoke: Callable[[], object]
    enabled: bool = True
    reason: str = ""  # Why the command is not available, for the tooltip.
    title: str = ""  # Instead of the usual caption.


class EditMenu(QObject):
    """Owns the entries; what they do is decided every time the menu opens."""

    def __init__(self, window, menu) -> None:
        super().__init__(menu)
        self._window = window
        self._commands: dict[str, _Command] = {}
        menu.setToolTipsVisible(True)
        menu.addSeparator()
        self.actions = {
            name: self._add(menu, name) for name in ("copy", "paste", "duplicate")
        }
        menu.addSeparator()
        self.actions |= {name: self._add(menu, name) for name in ("select_all", "delete")}
        self.retranslate_ui()
        menu.aboutToShow.connect(self.refresh)

    def _add(self, menu, name: str):
        action = menu.addAction("")
        action.setObjectName(f"selectorEdit_{name}")
        action.triggered.connect(lambda _checked=False: self._commands[name].invoke())
        return action

    def retranslate_ui(self) -> None:
        for name, title in (
            ("copy", QCoreApplication.translate("MenuBuilder", "Копировать")),
            ("paste", QCoreApplication.translate("MenuBuilder", "Вставить")),
            ("duplicate", QCoreApplication.translate("FrameActions", "Дублировать области…")),
            ("select_all", QCoreApplication.translate("MenuBuilder", "Выделить всё")),
            ("delete", QCoreApplication.translate("ElementContextMenuController", "Удалить")),
        ):
            command = self._commands.get(name)
            if command is not None and command.title:
                title = command.title
            self.actions[name].setText(f"{title}\t{_KEYS[name]}")

    def refresh(self) -> None:
        self._commands = self._canvas_commands()
        editor = self._window.undo_router.native_editor
        if editor is not None:
            self._commands |= _text_commands(editor)
        self.retranslate_ui()
        for name, action in self.actions.items():
            command = self._commands[name]
            action.setEnabled(command.enabled)
            action.setToolTip(command.reason)

    def _canvas_commands(self) -> dict[str, _Command]:
        canvas = self._window.canvas_controller
        subjects = selected_frames(canvas)
        # Built now and not on the click: "Paste" keeps the pointer position of
        # a menu opened from the keyboard, as the object menu does.
        frames = {command.id: command for command in frame_commands(canvas, subjects)}
        hidden = self._image_out_of_reach()
        elsewhere = hidden or self._other_panel_reason()
        contour = edited_contour(canvas, subjects)
        if contour is None:
            delete, delete_title = self._window.tools_panel.delete_requested.emit, ""
        else:  # The key deletes a vertex now, and so does the entry.
            delete = partial(edit_vertex, canvas, contour, "delete")
            delete_title = QCoreApplication.translate("MenuBuilder", "Удалить вершину")

        def command(invoke, reason, title="") -> _Command:
            return _Command(invoke, not reason, reason, title)

        return {
            "copy": command(frames["copy"].invoke, elsewhere or frames["copy"].reason),
            "paste": command(frames["paste_here"].invoke, elsewhere or frames["paste_here"].reason),
            # Its caption names the regions, so it does not depend on the focus.
            "duplicate": command(frames["duplicate"].invoke, hidden or frames["duplicate"].reason),
            "select_all": command(canvas.select_all_objects, elsewhere or _select_all_reason(canvas)),
            "delete": command(delete, elsewhere or _delete_reason(canvas, subjects), delete_title),
        }

    def _image_out_of_reach(self) -> str:
        if self._window.canvas_controller.document_tool_handler is not None:
            return QCoreApplication.translate(
                "MenuBuilder", "Сначала завершите работу с инструментом на изображении.")
        if self._window.canvas_map_layer.covers_image:
            return QCoreApplication.translate(
                "MenuBuilder", "Открыт обзор карты. Вернитесь к изображению.")
        return ""

    def _other_panel_reason(self) -> str:
        registry = self._window.undo_context_registry
        if (registry.active_adapter is registry.project_adapter
                and not _has_own_delete_key(self._window.undo_router.focus_widget, self._window)):
            return ""
        return QCoreApplication.translate(
            "MenuBuilder", "Сейчас активна другая панель. Щёлкните по изображению.")


def _has_own_delete_key(widget, window) -> bool:
    """Whether a panel around the widget deletes something of its own with Del."""
    key = QKeySequence(_KEYS["delete"])
    while widget is not None and widget is not window:
        if any(key in shortcut.keys() for shortcut in widget.findChildren(
                QShortcut, options=Qt.FindChildOption.FindDirectChildrenOnly)):
            return True
        widget = widget.parentWidget()
    return False


def _text_commands(editor) -> dict[str, _Command]:
    """What the context menu of the text field offers."""
    line = isinstance(editor, QLineEdit)
    selected = editor.hasSelectedText() if line else editor.textCursor().hasSelection()
    readable = not line or editor.echoMode() == QLineEdit.EchoMode.Normal
    writable = not editor.isReadOnly()
    delete = editor.del_ if line else lambda: editor.textCursor().removeSelectedText()
    return {
        "copy": _Command(editor.copy, selected and readable),
        "paste": _Command(editor.paste, writable),
        "select_all": _Command(editor.selectAll),
        "delete": _Command(delete, selected and writable),
    }


def _select_all_reason(canvas) -> str:
    if canvas.has_selectable_objects():
        return ""
    return QCoreApplication.translate("MenuBuilder", "На изображении нечего выделять.")


def _delete_reason(canvas, subjects) -> str:
    if canvas.region_draft_state()["cancel_available"] or canvas.magnetic_lasso_active():
        return ""  # The command takes back the last point of the unfinished outline.
    if not subjects:
        return QCoreApplication.translate("FrameActions", "Выберите области")
    if any(canvas.is_object_locked(subject.kind, subject.id) for subject in subjects):
        return QCoreApplication.translate("FrameActions", "Объект или его слой заблокирован")
    return ""
