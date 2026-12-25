"""Takes the draft to an agent. It belongs to the draft, not to the window: that may close meanwhile."""

from PySide6.QtCore import QCoreApplication, QObject, Signal

from feedback.agent_message import agent_message
from ui_common.agent_ui_hooks import agent_ui_hooks


class AgentDelivery(QObject):
    busy_changed = Signal(bool)
    sent = Signal(object)  # SentMessage
    refused = Signal(str)  # why the message has stayed in the draft, for the person

    def __init__(self, workspace):
        super().__init__(workspace)
        self.workspace = workspace
        self._messages = None
        self._ticket = 0
        self._taken = None

    @property
    def messages(self):
        """The port to the dialogues, None in a program without agents."""
        if self._messages is None:
            try:
                self.use(agent_ui_hooks().agent_messages())
            except RuntimeError:
                return None
        return self._messages

    def use(self, messages):
        self._messages = messages
        messages.done.connect(self._done)
        messages.refused.connect(self._refused)

    @property
    def busy(self):
        return bool(self._ticket)

    def composed(self):
        """The message as it would leave now. None when it cannot, and the person is told why."""
        workspace = self.workspace
        if workspace._closed or self.busy or workspace.support_is_sending():
            return None
        message = agent_message(workspace.draft, workspace.owners)
        if refusal := not_ready(message):
            self.refused.emit(refusal)
            return None
        return message

    def send(self, recipient, pictures=()):
        """``pictures`` as the person sees them."""
        message = self.composed()
        if message is None:
            return
        draft = self.workspace.draft
        self._taken = draft, draft.draft_id, draft.revision
        self._ticket = self._messages.send(recipient, message.text.strip(), objects=message.objects,
                                           images=picture_fields(pictures))
        self.busy_changed.emit(True)

    def _done(self, ticket, sent):
        if not self._answered(ticket):
            return
        draft, identity, revision = self._taken
        text = self.tr("Сообщение № {number} сохранено. {agent} {hint}.").format(
            number=sent.number, agent=sent.recipient.agent, hint=sent.recipient.hint)
        if (self.workspace.draft, draft.draft_id, draft.revision) == (draft, identity, revision):
            for_support = draft.image_file_path
            draft.clear()
            draft.set_image_file_path(for_support)
        else:
            text += " " + self.tr("Черновик за это время изменился и остался на месте.")
        self.workspace.status_changed.emit(text)
        self.sent.emit(sent)

    def _refused(self, ticket, text):
        if self._answered(ticket):
            self.refused.emit(text)

    def _answered(self, ticket):
        """Windows of dialogues use the same port, and an answer may come when the program is closing."""
        if ticket != self._ticket or self.workspace._closed:
            return False
        self._ticket = 0
        self.busy_changed.emit(False)
        return True


def not_ready(message):
    """Why an ``AgentMessage`` has to wait for the person; "" when it can leave."""
    translate = QCoreApplication.translate
    if message.gone:
        names = [translate("AgentDelivery", "№ {number} ({missing} из {count})").format(
                     number=item.number, missing=item.missing, count=item.count) if item.count > 1
                 else translate("AgentDelivery", "№ {number}").format(number=item.number) for item in message.gone]
        return translate("AgentDelivery", "Уже нет в проекте: {objects}. Нажмите «Убрать удалённые» над списком "
                         "и отправьте снова.").format(objects=", ".join(names))
    if message.unattached:
        return translate("AgentDelivery", "В тексте осталась ссылка на убранный объект «{label}». Удалите её из "
                         "текста.").format(label=message.unattached[0])
    return ""


def picture_fields(pictures):
    """The pictures of the strip as ``AgentMessages`` takes them."""
    return [{name: getattr(item, name)
             for name in ("data", "mime_type", "width", "height", "kind", "objects", "frame")} for item in pictures]
