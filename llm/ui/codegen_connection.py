"""Modeless guidance for an unavailable Screph Code connection."""

from PySide6.QtCore import QCoreApplication, QEvent, Qt, Signal
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QPushButton, QVBoxLayout


def codegen_connection_help() -> str:
    return QCoreApplication.translate("CodegenConnectionDialog",
        "Выберите backend Screph Code: Codex через ChatGPT/OpenCodex или OpenHands "
        "через профиль подключения API или локальной модели. Настройте подключение и модель "
        "в разделе «Подключения к моделям»; для внешнего приложения используйте отдельную "
        "кнопку Codex Desktop.")


class CodegenConnectionDialog(QDialog):
    llm_settings_requested = Signal()
    codex_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("codegenConnectionDialog")
        self.setWindowModality(Qt.WindowModality.NonModal)
        layout = QVBoxLayout(self)
        self.message = QLabel(self)
        self.message.setWordWrap(True)
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.message)
        self.buttons = QDialogButtonBox(self)
        self.configure_button = QPushButton(self)
        self.configure_button.setObjectName("configureCodegenLLM")
        self.codex_button = QPushButton(self)
        self.codex_button.setObjectName("selectCodexInstead")
        self.cancel_button = QPushButton(self)
        self.cancel_button.setObjectName("cancelCodegenSelection")
        for button in (self.configure_button, self.codex_button):
            self.buttons.addButton(button, QDialogButtonBox.ButtonRole.ActionRole)
            button.setAutoDefault(False)
        self.buttons.addButton(self.cancel_button, QDialogButtonBox.ButtonRole.RejectRole)
        self.cancel_button.setDefault(True)
        self.buttons.rejected.connect(self.reject)
        self.configure_button.clicked.connect(self._configure)
        self.codex_button.clicked.connect(self._codex)
        layout.addWidget(self.buttons)
        self.retranslate_ui()

    def _configure(self):
        self.accept()
        self.llm_settings_requested.emit()

    def _codex(self):
        self.accept()
        self.codex_requested.emit()

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Подключение для Screph Code"))
        self.message.setText(codegen_connection_help())
        self.configure_button.setText(self.tr("Подключения к моделям"))
        self.codex_button.setText(self.tr("Выбрать Codex Desktop"))
        self.cancel_button.setText(self.tr("Отмена"))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
