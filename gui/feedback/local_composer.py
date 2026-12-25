"""Shared local draft editor; observations and pixels remain feedback-owned."""
from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QHBoxLayout, QMenu, QPushButton, QToolButton, QVBoxLayout, QWidget

from feedback.draft import MAX_TEXT
from feedback.text_references import reference_ids
from ui_common.support_message_edit import SupportMessageEdit
from ui_common.voice_input import MessageDictation
from .attached import AttachedList
from .draft_actions import FeedbackDraftActions
from .picture_strip import PictureStrip
from .review import ContextReview


class LocalContextComposer(QWidget):
    recording_changed = Signal(bool)

    def __init__(self, workspace, parent):
        super().__init__(parent)
        self.workspace = workspace
        self.dictation = self._recorder = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.editor = SupportMessageEdit(self)
        self.editor.setObjectName("feedbackLocalMessage")
        self.editor.set_message_text(workspace.draft.text)
        self.editor.setMinimumHeight(160)
        self.editor.setTabChangesFocus(True)
        layout.addWidget(self.editor, 1)
        self.editor.textChanged.connect(self._text_changed)
        workspace.changed.connect(self._refresh_text)
        self.review = ContextReview(workspace, self.editor, self, for_agent=True)
        self.review.pick_requested.connect(self._pick)
        self.review.region_requested.connect(workspace.begin_region)
        self.editor.limit_exceeded.connect(lambda: workspace.status_changed.emit(
            self.tr("Объект не вставлен в текст: черновик длиннее {limit} знаков.").format(limit=MAX_TEXT)))
        self.editor.insertion_position_lost.connect(lambda: workspace.status_changed.emit(
            self.tr("Текст в месте вставки изменился. Установите курсор и повторите выбор объектов.")))
        if not workspace.draft.inline_references:
            self.editor.moveCursor(QTextCursor.MoveOperation.End)
            workspace.draft.set_inline_references(True)
            self.insert_context_references(tuple(item.id for item in workspace.draft.objects))
        self.row = row = QHBoxLayout()
        self.pick_button = QPushButton(self)
        self.pick_button.clicked.connect(self._pick)
        row.addWidget(self.pick_button)
        self.region_button = QPushButton(self)
        # clicked(bool) must not be interpreted as an explicit window argument.
        self.region_button.clicked.connect(lambda: workspace.begin_region())
        row.addWidget(self.region_button)
        self.draft_button = QToolButton(self)
        self.draft_button.setObjectName("feedbackDraftActionsButton")
        self.draft_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.draft_button)
        self.draft_button.setMenu(menu)
        self.draft_actions = FeedbackDraftActions(menu, workspace)
        row.addWidget(self.draft_button)
        row.addStretch()
        layout.addLayout(row)
        self.attached = AttachedList(workspace, self)
        self.attached.menu_requested.connect(self.review.open_menu_for)
        layout.addWidget(self.attached)
        self.pictures = PictureStrip(workspace, self)
        layout.addWidget(self.pictures)
        self.retranslate_ui()

    def find_microphone(self):
        """That of the open Selector window, which may have closed or opened since the last time."""
        recorder = getattr(self.workspace.selector, "ui_manager", None)
        if recorder is self._recorder or self.recording:
            return
        if self.dictation is not None:
            self.dictation.button.deleteLater()
            self.dictation.deleteLater()
        self._recorder, self.dictation = recorder, None
        if recorder is not None:
            self.dictation = MessageDictation(self.editor, recorder, self)
            self.dictation.recording_changed.connect(self.recording_changed)
            self.dictation.refused.connect(self.workspace.status_changed)
            self.row.insertWidget(0, self.dictation.button)

    @property
    def recording(self):
        return self.dictation is not None and self.dictation.recording

    def capture_context_cursor(self):
        self.editor.capture_context_cursor()

    def _pick(self):
        self.capture_context_cursor()
        self.workspace.begin()

    def insert_context_references(self, identities):
        by_id = {item.id: item for item in self.workspace.draft.objects}
        linked = reference_ids(self.workspace.draft.text)
        return self.editor.insert_context_references(tuple(
            by_id[key] for key in identities if key in by_id and key not in linked))

    def _text_changed(self):
        text = self.editor.message_text()
        if len(text) > MAX_TEXT:
            with QSignalBlocker(self.editor):
                self.editor.set_message_text(self.workspace.draft.text)
            self.workspace.status_changed.emit(self.tr("Черновик длиннее {limit} знаков. Сократите вставляемый текст.").format(limit=MAX_TEXT))
            return
        self.workspace.draft.set_text(text)

    def _refresh_text(self):
        if self.editor.message_text() != self.workspace.draft.text:
            with QSignalBlocker(self.editor):
                self.editor.set_message_text(self.workspace.draft.text)

    def retranslate_ui(self):
        self.editor.setPlaceholderText(self.tr("Напишите, что сделать. Вложенный объект стоит в тексте под своим номером. "
                                               "Ctrl+Enter — отправить."))
        self.editor.setAccessibleName(self.tr("Сообщение с контекстом интерфейса"))
        self.pick_button.setText(self.tr("Выбрать объекты"))
        self.region_button.setText(self.tr("Область окна…"))
        self.draft_button.setText(self.tr("Черновик"))
        self.draft_button.setAccessibleName(self.tr("Действия с черновиком"))
