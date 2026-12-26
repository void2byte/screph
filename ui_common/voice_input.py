"""Small, feature-neutral controls for starting voice text input."""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QDockWidget,
    QHBoxLayout,
    QSizePolicy,
    QStyle,
    QToolButton,
    QWidget,
)

from .assets import load_icon


class VoiceInputButton(QToolButton):
    """Consistent microphone action placed beside an editable text field."""

    requested = Signal()

    def __init__(
        self,
        *,
        tooltip: str,
        accessible_name: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("VoiceInputButton")
        self.setIcon(
            load_icon(
                "voice_annotation_action.svg",
                QStyle.StandardPixmap.SP_MediaVolume,
            )
        )
        self.setIconSize(QSize(18, 18))
        self.setMinimumSize(30, 30)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setAutoRaise(True)
        self.setToolTip(str(tooltip))
        self.setAccessibleName(str(accessible_name))
        self.clicked.connect(self.requested)


class VoiceInputRow(QWidget):
    """An editor plus a non-compressing microphone action."""

    requested = Signal(object)

    def __init__(
        self,
        editor: QWidget,
        *,
        tooltip: str,
        accessible_name: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.editor = editor
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(editor, 1)
        self.voice_button = VoiceInputButton(
            tooltip=tooltip,
            accessible_name=accessible_name,
            parent=self,
        )
        self.voice_button.requested.connect(
            lambda: self.requested.emit(self.editor)
        )
        layout.addWidget(
            self.voice_button,
            0,
            Qt.AlignmentFlag.AlignTop,
        )


class MessageDictation(QObject):
    """The microphone of a message field. A chat may submit with the recorder's checkmark.

    Words go in where the cursor stood when the recording began. The rest of the text, the references
    in it and the undo history stay. ``recorder`` is the ``UIManager`` of the Selector window.
    """

    recording_changed = Signal(bool)
    refused = Signal(str)  # why no recording begins, for the person

    def __init__(self, field, recorder, parent: QWidget, *, send_button=None) -> None:
        super().__init__(parent)
        self.send_button = send_button
        self.field, self.recording = field, False
        self.moving = False  # the window is changing its place: the field is hidden for a moment only
        self._recorder = recorder
        self._cursor: QTextCursor | None = None
        self._position = 0
        self._keep: Callable[[str], None] | None = None
        self.button = VoiceInputButton(tooltip="", accessible_name="", parent=parent)
        self.button.setObjectName("messageDictation")
        self.button.requested.connect(lambda: self.finish() if self.recording else self.start())
        recorder.voice_annotation_handler.editor_activity_changed.connect(self._activity_changed)
        parent.installEventFilter(self)
        field.installEventFilter(self)
        self.retranslate_ui()

    def _writable(self) -> bool:
        return self.field.isEnabled() and not self.field.isReadOnly()

    def start(self) -> bool:
        if self.recording or not self._writable():
            return False
        if not self._recorder.can_dictate():
            self.refused.emit(self.tr("Голосовой ввод недоступен. Проверьте настройки распознавания речи."))
            return False
        self._keep = None
        self._cursor = QTextCursor(self.field.textCursor())
        self._cursor.setPosition(self._cursor.selectionEnd())  # dictated words replace nothing
        self._position = self._cursor.position()
        self._recorder.dictate_message(self)
        return True

    def finish(self) -> None:
        if self.recording:
            if self.send_button is not None and self._keep is None:
                self._recorder.voice_annotation_handler.stop_for_review()
            else:
                self._recorder.auto_finalize_if_pending()

    def leave(self, keep: Callable[[str], None]) -> None:
        """The field is about to show another text: the words of this recording go to ``keep``."""
        if self.recording and self._keep is None:
            self._keep = keep
            self.finish()

    def interrupted(self) -> None:
        """The Selector window has closed and ended the recording: what was not recognized yet is lost."""
        self.refused.emit(self.tr("Окно Selector закрыто, запись прервана. Проверьте текст сообщения."))

    def insert(self, text: str, *, send: bool = False) -> bool:
        """The recorder gives the recognized words, once. False: the field exists no more."""
        if self._keep is not None:
            self._keep(text)
            return True
        cursor = self._cursor
        if cursor.isNull():
            return False
        if self._position and not cursor.position():
            cursor.movePosition(QTextCursor.MoveOperation.End)  # the whole text has been replaced meanwhile
        document, position = cursor.document(), cursor.position()
        before = document.characterAt(position - 1) if position else ""
        after = document.characterAt(position) if position < document.characterCount() - 1 else ""
        text = (" " if before and not before.isspace() else "") + text
        text += " " if after and not after.isspace() and after not in ".,;:!?)»…" else ""
        cursor.insertText(text, QTextCharFormat())
        self.field.setTextCursor(cursor)
        self.field.setFocus(Qt.FocusReason.OtherFocusReason)
        if send and self.send_button is not None and self.field.isVisible() and self._writable():
            if not self.send_button.busy:
                self.send_button.click()
        return True

    def _activity_changed(self, active: bool) -> None:
        request = self._recorder.voice_annotation_handler.current_request
        recording = active and request is not None and request.consumer_context is self
        if recording != self.recording:
            self.recording = recording
            self.retranslate_ui()
            self.recording_changed.emit(recording)

    def retranslate_ui(self) -> None:
        text = self.tr("Завершить диктовку") if self.recording else self.tr("Надиктовать сообщение агенту")
        self.button.setAccessibleName(text)
        if self.send_button is not None:
            text += "\n" + self.tr(
                "Галочка отправит всё сообщение вместе с текстом и вложениями из чата. "
                "Нажмите «Стоп», чтобы проверить диктовку."
            )
        self.button.setToolTip(text)
        self.button.setEnabled(self.recording or self._writable())

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self.field:
            if event.type() in (QEvent.Type.EnabledChange, QEvent.Type.ReadOnlyChange):
                if not self._writable():  # The message is leaving: later words would join the next one.
                    self._recorder.forget_dictation(self)
                self.retranslate_ui()
        elif event.type() == QEvent.Type.Hide and not self.moving:
            if self._in_panel() and not event.spontaneous():
                QTimer.singleShot(0, self, lambda: self.parent().isVisible() or self._out_of_sight())
            else:
                self._out_of_sight()
        elif event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        return super().eventFilter(watched, event)

    def _in_panel(self) -> bool:
        """Qt hides a dock panel and shows it again at once when the person takes it off the window or puts it back."""
        widget = self.parent()
        while widget is not None and not isinstance(widget, QDockWidget):
            widget = widget.parentWidget()
        return widget is not None

    def _out_of_sight(self) -> None:
        self._recorder.forget_dictation(self)
        if self.recording:
            self._recorder.voice_annotation_handler.finish_out_of_sight()


__all__ = ["MessageDictation", "VoiceInputButton", "VoiceInputRow"]
