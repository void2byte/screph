"""«Сообщить …» in the menu of an object: the chat with the agent gets the object in its field."""

from PySide6.QtGui import QAction


def add_message_action(menu, widget, references):
    """``widget`` lies in the window of the objects. A window which gives no objects has no such command."""
    while (binding := getattr(widget, "_feedback_binding", None)) is None:
        widget = widget.parentWidget()
        if widget is None:
            return
    if binding.workspace.picker.has_provider(widget):
        menu.addAction(MessageAction(menu, binding.workspace, widget, references))


class MessageAction(QAction):
    """Names the one who gets the message, also when the list of agents comes after the menu."""

    def __init__(self, menu, workspace, window, references):
        super().__init__(menu)
        self.setObjectName("messageAboutObjects")
        self._workspace, self._window = workspace, window
        self.triggered.connect(lambda: workspace.message(window, references))
        messages = workspace.agent_delivery.messages
        if messages is not None:
            messages.changed.connect(self._show_name)
            messages.refresh()
        self._show_name()

    def _show_name(self):
        recipient = self._workspace.message_recipient(self._window)
        if recipient == "support":
            text = self.tr("Сообщить в поддержку…")
        elif recipient is None:  # nobody can be written to
            text = self.tr("Сообщить агенту…")
        elif recipient.own:
            text = self.tr("Сообщить агенту Screph…")
        else:
            text = self.tr("Сообщить {agent}…").format(agent=recipient.agent.replace("&", "&&"))
        self.setText(text)
