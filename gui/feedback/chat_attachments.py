"""What goes with the next message of a chat: the objects under their numbers and exactly the pictures shown here.

The chat keeps the text and the recipient. This draft lives in memory and has nothing to do with the one for support.
"""

import logging

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QVBoxLayout, QWidget

from feedback.agent_message import agent_message
from feedback.draft import MAX_OBJECTS, FeedbackDraft
from .agent_delivery import not_ready, picture_fields
from .attached import AttachedList
from .picture_strip import PictureStrip
from .workspace import drop_gone, selected_objects, set_name

VISIBLE_ROWS = 3

logger = logging.getLogger(__name__)


class ChatAttachments(QWidget):
    changed = Signal()  # the draft
    said = Signal(str)  # why the message has stayed or what it waits for, for the line beside the field
    unsaid = Signal(str)  # these words are no longer true; the line may already show others

    def __init__(self, workspace, source, parent=None):
        """``source``: the window whose objects are attached."""
        super().__init__(parent)
        self._workspace, self._source = workspace, source
        self.owners = workspace.owners
        self.draft = FeedbackDraft()
        self.draft.subscribe(self._draft_changed)
        self._aside = False
        self._deliver = None  # takes the message when its pictures are checked
        self._leaving = None  # the observations that go with it, until the chat says what has become of it
        self._not_attached = ""  # why the last attempt to attach has failed
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.objects = AttachedList(self, self, visible_rows=VISIBLE_ROWS)
        self.pictures = PictureStrip(self, self, one_row=True)
        layout.addWidget(self.objects)
        layout.addWidget(self.pictures)
        self.pictures.waiting.connect(self._checking)
        self.pictures.confirmed.connect(self._confirmed)
        self.pictures.outdated.connect(self._outdated)
        self.hide()

    @property
    def filled(self):
        return bool(self.draft.objects)

    def _draft_changed(self, _draft):
        self.changed.emit()
        self.show_filled()

    def show_filled(self):
        self.setVisible(self.filled and not self._aside)

    def set_aside(self, aside):
        """An earlier message being changed takes no objects: they wait out of sight for the next one."""
        if aside:
            self.recall()
        self._aside = aside
        self.show_filled()

    def attach(self, references=None):
        """The objects which a menu names, or what is selected."""
        picker = self._workspace.picker
        try:
            self.draft.attach(selected_objects(picker.capture_current(
                self._source, references, max_observations=MAX_OBJECTS - len(self.draft.observations))))
        except (ValueError, RuntimeError, TypeError, KeyError):
            logger.warning("feedback.chat.not_attached", exc_info=True)
            self._not_attached = self.tr(
                "Приложить не удалось: выделите объекты в Selector и завершите текущий жест. "
                "К сообщению прилагается до {limit} объектов.").format(limit=MAX_OBJECTS)
            self.said.emit(self._not_attached)
        else:
            if self._not_attached:
                self.unsaid.emit(self._not_attached)
                self._not_attached = ""
        finally:
            picker.actions.retain(self._workspace.draft.observations)

    def remove_gone(self):
        drop_gone(self.draft, self.owners)

    # -- the message leaves

    def send(self, deliver):
        """``deliver(objects, images)`` is called when everything is as the person sees it. ``sent`` or ``kept``
        answers it."""
        if self._leaving is None and self._ready() is not None:
            self._deliver, self._leaving = deliver, frozenset(item.id for item in self.draft.observations)
            self.setEnabled(False)
            self.pictures.confirm()

    def _ready(self):
        message = agent_message(self.draft, self.owners)
        if message.ready:
            return message
        self.objects.refresh()  # shows what is gone, with the button that takes it out
        self._refuse(not_ready(message))
        return None

    def _confirmed(self, pictures):
        if self._deliver is not None and (message := self._ready()) is not None:
            deliver, self._deliver = self._deliver, None
            deliver(message.objects, picture_fields(pictures))

    def _checking(self, busy):
        if self._deliver is not None:  # otherwise the line says why the message has been recalled
            self.said.emit(self.tr("Проверяю картинки…") if busy else "")

    def _outdated(self, reason):
        if self._deliver is not None:
            self._refuse(reason)

    def _refuse(self, reason):
        self.kept()
        self.said.emit(reason)

    def recall(self):
        """The field has got another dialogue or another text before the pictures were checked."""
        if self._deliver is not None:
            self._refuse(self.tr("Сообщение не отправлено: в поле уже другое."))

    def sent(self):
        """The message is in the dialogue. What the person has attached meanwhile stays."""
        if self._leaving is not None:
            leaving = self._leaving
            self.kept()
            self.draft.drop(leaving, set_name)
            if not self.filled:
                self.draft.clear()

    def kept(self):
        self._deliver = self._leaving = None
        self.setEnabled(True)


def chat_attachments(source, parent=None):
    """For a chat of the window ``source``; None when that window gives no objects."""
    binding = getattr(source, "_feedback_binding", None)
    if binding is None or not binding.workspace.picker.has_provider(source):
        return None
    return ChatAttachments(binding.workspace, source, parent)
