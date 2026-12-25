"""One visible permission preference shared by Agent and Code settings."""

from PySide6.QtCore import QEvent, QSignalBlocker, Signal, Qt
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ui_common.information_popover import InformationButton

from runtime.agent_hosts.codex.permission_policy import PERMISSION_MODE_KEY, capture_permission_policy
from os import PathLike
from settings_modules.change_history import get_settings_history, user_settings_change


class CodexPermissionWidget(QWidget):
    permission_changed = Signal()

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.setObjectName("screphAgentPermissions")
        self._settings = settings
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.label = QLabel(self)
        self.mode = QComboBox(self)
        self.mode.setObjectName("screphAgentPermissionMode")
        self.mode.addItem("", "full_access")
        self.mode.addItem("", "confirm")
        self.mode.setCurrentIndex(self.mode.findData(capture_permission_policy(settings).mode))
        self.label.setBuddy(self.mode)
        self.help_button = InformationButton(self)
        self.help_button.setObjectName("codexPermissionsInformation")
        self.status = QLabel(self)
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.hide()
        title_row = QHBoxLayout()
        title_row.addWidget(self.label)
        title_row.addWidget(self.help_button)
        title_row.addStretch(1)
        layout.addLayout(title_row)
        for widget in (self.mode, self.status):
            layout.addWidget(widget)
        self.mode.activated.connect(self._select)
        self.retranslate_ui()

    def _select(self):
        history = get_settings_history(self._settings) if isinstance(getattr(self._settings, "settings_path", None), (str, PathLike)) else None
        with user_settings_change("codex.permissions", history=history):
            selected = self.mode.currentData()
            if self._settings.set_setting(PERMISSION_MODE_KEY, selected) is False:
                with QSignalBlocker(self.mode):
                    self.mode.setCurrentIndex(self.mode.findData(capture_permission_policy(self._settings).mode))
                self.status.setText(self.tr("Не удалось сохранить режим разрешений."))
                self.status.show()
                return
            self.status.hide()
            self.permission_changed.emit()

    def load_settings(self):
        with QSignalBlocker(self.mode):
            self.mode.setCurrentIndex(self.mode.findData(capture_permission_policy(self._settings).mode))
        self.status.hide()

    def retranslate_ui(self):
        self.label.setText(self.tr("Разрешения агента и кодовых задач"))
        self.mode.setItemText(0, self.tr("Полный доступ"))
        self.mode.setItemText(1, self.tr("Запрашивать подтверждение"))
        self.mode.setAccessibleName(self.label.text())
        self.help_button.set_content(self.tr("О разрешениях агента и кодовых задач"), self.tr(
            "Полный доступ: агент применяет действия в рамках задания и выполняет его кодовые блоки "
            "без отдельных подтверждений; Codex в Screph получает полный доступ к файлам и командам. "
            "Режим подтверждения запрашивает проверку кодовых блоков и команд: "
            "нативная задача Codex использует sandbox рабочего каталога, "
            "а инструменты Screph Code проверяют команды через запросы в программе. "
            "В пошаговом режиме каждое изменение по-прежнему проверяет пользователь. "
            "Выбор применяется к новым заданиям. Запущенное задание сохраняет свой режим. "
            "Codex Desktop использует собственные разрешения."))
        self.mode.setToolTip(self.label.text())
        if self.status.isVisible():
            self.status.setText(self.tr("Не удалось сохранить режим разрешений."))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
