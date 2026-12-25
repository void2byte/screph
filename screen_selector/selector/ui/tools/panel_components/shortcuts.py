"""Manual Canvas command routing and presentation; no Qt key registrations."""

from PySide6.QtCore import QEvent, QObject
from PySide6.QtGui import QKeySequence

from ui_common.shortcut_service import event_sequences


def _canvas_bindings(panel):
    """Canvas commands and their shortcuts, as the shared service resolved them."""
    service = panel.shortcut_service
    return {
        action_id: service.sequence(action_id)
        for action_id in service.definitions
        if action_id.startswith("canvas.")
    }


def command_sequence(panel, action_id):
    """Return the PortableText shortcut of a Canvas command, if it has one."""

    return _canvas_bindings(panel).get(str(action_id)) or None


def command_display(panel, action_id):
    """Format the same binding that Canvas key dispatch uses."""

    sequence = command_sequence(panel, action_id)
    if not sequence:
        return ""
    return QKeySequence.fromString(
        sequence, QKeySequence.SequenceFormat.PortableText
    ).toString(QKeySequence.SequenceFormat.NativeText)


def command_ids(panel):
    """Return the Canvas commands that key routing knows."""

    return tuple(_canvas_bindings(panel))


def matching_command(panel, event):
    # The layout's own key wins; under a non-Latin layout the physical key's
    # Latin letter matches the Latin bindings (S arrives as Ы in Russian).
    bindings = _canvas_bindings(panel)
    for event_sequence in event_sequences(event):
        command = next(
            (action_id for action_id, sequence in bindings.items() if sequence and sequence == event_sequence),
            None,
        )
        if command is not None:
            return command
    return None


def handle_key(panel, event):
    command = matching_command(panel, event)
    # The Canvas itself opens the palette and starts dictation; its pickers have neither.
    if command in {None, "canvas.palette.open", "canvas.agent.voice_task"}:
        return False
    event.accept()
    if event.isAutoRepeat():
        return True
    guard = panel.tool_activation_guard
    if callable(guard) and not guard():
        return True
    if command == "canvas.tool.previous":
        panel.activate_previous_tool()
    elif command.startswith("canvas.intent."):
        intent = command.removeprefix("canvas.intent.")
        panel.select_creation_intent(intent)
    elif command.startswith("canvas.shape."):
        shape = command.removeprefix("canvas.shape.")
        panel.select_creation_shape(shape)
    elif command.startswith("canvas.tool."):
        panel.activate_mode(command.removeprefix("canvas.tool."))
    return True


class PickerShortcutFilter(QObject):
    """The non-editable picker owns keyboard input while its popup has focus."""

    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        combo = panel.creation_intent_combo
        for widget in (combo, combo.view(), combo.view().viewport()):
            widget.installEventFilter(self)

    def eventFilter(self, watched, event):
        if not isinstance(watched, QObject) or not isinstance(event, QEvent):
            return False
        if event.type() not in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress):
            return super().eventFilter(watched, event)
        if self.panel.creation_intent_combo.isEditable():
            return False
        if event.type() == QEvent.Type.ShortcutOverride and matching_command(
            self.panel, event
        ):
            event.accept()
            return True
        if event.type() == QEvent.Type.KeyPress and handle_key(self.panel, event):
            return True
        return super().eventFilter(watched, event)
