"""Non-modal chat dialog composing the shared asynchronous skills browser."""
from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import QDialog, QVBoxLayout

from .agent_skills_view import SkillsBrowser, SkillsBrowserPorts


class SkillsDialog(QDialog):
    use_requested = Signal(object)
    create_requested = Signal(str)

    def __init__(self, service, parent=None, *, ports: SkillsBrowserPorts):
        super().__init__(parent)
        self.setObjectName("agentSkillsDialog")
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.resize(720, 520)
        self.browser = SkillsBrowser(service, self, ports=ports)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.browser)
        self.browser.use_requested.connect(self.use_requested)
        self.browser.create_requested.connect(self.create_requested)
        self.browser.close_requested.connect(self.close)
        # These are the dialog's public interactive controls, shared with the view.
        self.search = self.browser.search
        self.skills_list = self.browser.skills_list
        self.details = self.browser.details
        self.preview = self.browser.preview
        self.status = self.browser.status
        self.profile_note = self.browser.profile_note
        self.refresh_button = self.browser.refresh_button
        self.create_button = self.browser.create_button
        self.toggle_button = self.browser.toggle_button
        self.open_button = self.browser.open_button
        self.use_button = self.browser.use_button
        self.close_button = self.browser.close_button
        self.retranslate_ui()

    def refresh(self):
        self.browser.refresh()

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Навыки"))
        self.browser.retranslate_ui()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    def closeEvent(self, event):
        self.browser.stop()
        super().closeEvent(event)

    def reject(self):
        self.browser.stop()
        super().reject()
