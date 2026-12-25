"""Compact status of the existing promoted-model list, not a second catalog."""

from ui_common.compact_icons import set_compact_icon
from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget


class ModelCatalogStatus(QWidget):
    refresh_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.state, self.error = "idle", ""
        self.setObjectName("learningModelCatalogStatus")
        self.label = QLabel(self)
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setWordWrap(True)
        self.label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.refresh_button = QPushButton(self)
        self.refresh_button.setObjectName("learningRefreshModelCatalog")
        self.refresh_button.clicked.connect(self.refresh_requested.emit)
        self.details = QPlainTextEdit(self)
        self.details.setObjectName("learningModelCatalogError")
        self.details.setReadOnly(True)
        self.details.setMaximumHeight(self.fontMetrics().lineSpacing() * 5)
        row = QHBoxLayout()
        row.addWidget(self.label, 1)
        row.addWidget(self.refresh_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(row)
        layout.addWidget(self.details)
        self.set_state("idle")

    def set_state(self, state, error=""):
        if state not in {"idle", "checking", "ready", "failed", "stale"}:
            raise ValueError("Invalid model catalog presentation state")
        self.state, self.error = state, str(error)
        self.retranslate_ui()

    def retranslate_ui(self):
        messages = {"idle": self.tr("Каталог моделей не запрошен."),
                    "checking": self.tr("Проверяем модели проекта и целостность файлов…"),
                    "ready": self.tr("Каталог моделей проверен."),
                    "stale": self.tr("Контекст изменился. Обновите каталог моделей."),
                    "failed": self.tr("Каталог моделей не прошёл проверку. Модели недоступны до успешного обновления.")}
        self.label.setText(messages[self.state])
        self.label.setAccessibleName(messages[self.state])
        set_compact_icon(self.refresh_button, self.tr("Обновить модели"), glyph='refresh',
                         tooltip=self.tr("Повторный запрос заменяет ожидающую проверку, не создавая дополнительные потоки."))
        self.details.setPlainText(self.error)
        self.details.setAccessibleName(self.tr("Подробности проверки каталога моделей"))
        self.details.setVisible(bool(self.error))
        self.setVisible(self.state != "idle")

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)
