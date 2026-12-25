"""The wish to delete the conversation: asked in place, visible while it stands, reversible."""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QWidget

from .request_card import error_text
from .styles import quiet_panel_style


class DeletionPanel(QFrame):
    def __init__(self, session, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.session = session
        self._asking = False
        self.setObjectName("supportChatDeletion")
        self.setStyleSheet(quiet_panel_style("supportChatDeletion"))
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 6, 6, 6)
        self.label = QLabel(self)
        self.label.setObjectName("supportChatDeletionText")
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setWordWrap(True)
        row.addWidget(self.label, 1)
        self.confirm = QPushButton(self)
        self.confirm.setObjectName("supportChatDeletionConfirm")
        self.confirm.clicked.connect(self._confirmed)
        row.addWidget(self.confirm)
        self.cancel = QPushButton(self)
        self.cancel.setObjectName("supportChatDeletionCancel")
        self.cancel.clicked.connect(self._cancelled)
        row.addWidget(self.cancel)
        self.sync()

    @property
    def available(self) -> bool:
        """Whether there is a conversation that the person can still ask to delete."""
        asked, _busy, _error = self.session.deletion
        return asked == "" and bool((self.session.thread or {}).get("messages"))

    def ask(self) -> None:
        if self.available:
            self._asking = True
            self.sync()
            self.confirm.setFocus()

    def _confirmed(self) -> None:
        self.session.ask_deletion(True)

    def _cancelled(self) -> None:
        if self.session.deletion[0]:
            self.session.ask_deletion(False)
        else:
            self._asking = False
            self.sync()

    def sync(self) -> None:
        asked, busy, error = self.session.deletion
        if asked or not self.available:
            self._asking = False
        self.setVisible(bool(asked) or self._asking)
        text = (self.tr("Вы попросили удалить переписку.") if asked else self.tr(
            "Попросить разработчика удалить переписку с сервера? Пока он этого не сделал, просьбу можно отменить."))
        self.label.setText(f"{text}\n{error_text(error)}" if error else text)
        self.confirm.setText(self.tr("Попросить удалить"))
        self.confirm.setVisible(not asked)
        self.cancel.setText(self.tr("Отменить") if asked else self.tr("Отмена"))
        for button in (self.confirm, self.cancel):
            button.setEnabled(not busy)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.sync()
