"""A quiet line in the chat: what the last start did with the received changes without the person."""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QLabel, QWidget

from .controller import ProgramChangesController


class StartNotice(QLabel):
    def __init__(self, controller: ProgramChangesController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("programChangesNotice")
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(True)
        self._controller = controller
        controller.changed.connect(self.sync)
        self.sync()

    def sync(self) -> None:
        self.setText("\n".join(self._controller.notices))
        self.setVisible(bool(self.text()))

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.sync()
