"""Visible, non-blocking wait for already admitted application shutdown."""
from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QDialog, QLabel, QProgressBar, QVBoxLayout


class ShutdownProgressDialog(QDialog):
    def __init__(self):
        super().__init__()
        self.setObjectName("applicationShutdownProgress")
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.CustomizeWindowHint
                            | Qt.WindowType.WindowTitleHint)
        self.message = QLabel(self)
        self.message.setWordWrap(True)
        self.progress = QProgressBar(self)
        self.progress.setRange(0, 0)
        layout = QVBoxLayout(self)
        layout.addWidget(self.message)
        layout.addWidget(self.progress)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Завершение Screph"))
        self.message.setText(self.tr(
            "Ожидаем завершения фоновых задач и освобождения ресурсов. "
            "Приложение закроется автоматически."
        ))

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def reject(self):
        # Shutdown has already been admitted; hiding this window would make a
        # long installation look like another unexplained tray-only process.
        pass

    def closeEvent(self, event):
        event.ignore()
