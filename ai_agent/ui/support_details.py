"""The records of the dialogues with their numbers and paths, for a question to support."""
from __future__ import annotations

from PySide6.QtCore import QEvent, Signal
from PySide6.QtWidgets import QCheckBox, QDialog, QLabel, QPlainTextEdit, QVBoxLayout

from ai_agent.external.window_titles import process_details


class SupportDetails(QDialog):
    """Opens and changes no dialogue. The owner writes ``records`` for the words of its search."""

    asked = Signal()  # the window has come, or another scope is chosen

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("agentSupportDetails")
        self.resize(560, 420)
        layout = QVBoxLayout(self)
        self.instance = QLabel(self)
        self.instance.setWordWrap(True)
        self.all_projects = QCheckBox(self)
        self.all_projects.toggled.connect(self.asked)
        self.records = QPlainTextEdit(self)
        self.records.setObjectName("agentSupportRecords")
        self.records.setReadOnly(True)
        for widget in (self.instance, self.all_projects, self.records):
            layout.addWidget(widget)
        self.retranslate_ui()

    def showEvent(self, event):
        super().showEvent(event)
        self.instance.setText(self.tr("Этот экземпляр: {details}").format(details=process_details()))
        self.asked.emit()

    def write(self, text):
        if self.records.toPlainText() != text:
            self.records.setPlainText(text)

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Сведения для поддержки"))
        self.records.setAccessibleName(self.tr("Сведения для поддержки"))
        self.records.setPlaceholderText(self.tr("Нет записей."))
        self.all_projects.setText(self.tr("Все проекты"))
        self.all_projects.setToolTip(self.tr("Показать сведения по всем проектам без переключения чата."))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
