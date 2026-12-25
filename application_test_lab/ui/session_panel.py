"""Editable launch settings and discoverable agent-control connection."""

from ui_common.compact_icons import set_compact_icon

from PySide6.QtCore import QT_TRANSLATE_NOOP

from pathlib import Path
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QApplication, QComboBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QWidget

from ..controller import LaunchSettings


class SessionPanel(QWidget):
    settings_changed = Signal()
    launch_requested = Signal()

    def __init__(self, settings: LaunchSettings, descriptor_path: Path, parent=None):
        super().__init__(parent)
        self.project_root = settings.project_root
        layout = QFormLayout(self)
        layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.config_edit = QLineEdit(str(settings.config_root), self)
        self.workspace_edit = QLineEdit(str(settings.workspace_root), self)
        self.python_edit = QLineEdit(str(settings.python_executable), self)
        from ..model_access import default_model_config_root
        self.models_edit = QLineEdit(str(settings.model_config_root or default_model_config_root()), self)
        for key, label, edit in (
            ("Config", QT_TRANSLATE_NOOP("SessionPanel", "Изолированная конфигурация"), self.config_edit),
            ("Workspace", QT_TRANSLATE_NOOP("SessionPanel", "Рабочие данные тестов"), self.workspace_edit),
            ("Python", "Python", self.python_edit),
            ("Models", QT_TRANSLATE_NOOP("SessionPanel", "Настройки подключений и вход ChatGPT"), self.models_edit),
        ):
            edit.setObjectName(f"applicationTestLab{key}Path")
            edit.editingFinished.connect(self.settings_changed)
            layout.addRow(self.tr(label), edit)
        self.platform = QComboBox(self)
        for label, value in ((QT_TRANSLATE_NOOP("SessionPanel", "Обычное окно"), ""), (QT_TRANSLATE_NOOP("SessionPanel", "Без вывода на экран"), "offscreen")):
            self.platform.addItem(self.tr(label), value)
        self.platform.setCurrentIndex(self.platform.findData(settings.platform))
        self.platform.currentIndexChanged.connect(self.settings_changed)
        layout.addRow(self.tr("Окно приложения"), self.platform)
        self.launch_button = QPushButton(self.tr("Запустить Screph"), self)
        self.launch_button.setObjectName("applicationTestLabLaunchButton")
        self.launch_button.clicked.connect(self.launch_requested)
        layout.addRow(self.launch_button)
        self.hint = QLabel(self)
        self.hint.setWordWrap(True)
        layout.addRow(self.hint)
        self.control_file = QLineEdit(str(descriptor_path), self)
        self.control_file.setObjectName("applicationTestLabControlFile")
        self.control_file.setReadOnly(True)
        self.copy_button = QPushButton(self)
        self.copy_button.setObjectName("applicationTestLabCopyControlCommand")
        self.copy_button.clicked.connect(lambda: QApplication.clipboard().setText(
            f'.\\.venv\\Scripts\\python.exe -m application_test_lab control --session "{descriptor_path}" status'
        ))
        self._control_row = QHBoxLayout()
        self._control_row.addWidget(self.control_file, 1)
        self._control_row.addWidget(self.copy_button)
        layout.addRow(self.tr("Файл подключения агента"), self._control_row)
        self.retranslate_ui()

    def retranslate_ui(self):
        form = self.layout()
        form.labelForField(self.config_edit).setText(self.tr("Изолированная конфигурация"))
        form.labelForField(self.workspace_edit).setText(self.tr("Рабочие данные тестов"))
        form.labelForField(self.python_edit).setText(self.tr("Python"))
        form.labelForField(self.models_edit).setText(self.tr("Настройки подключений и вход ChatGPT"))
        form.labelForField(self.platform).setText(self.tr("Окно приложения"))
        form.labelForField(self._control_row).setText(self.tr("Файл подключения агента"))
        self.platform.setItemText(0, self.tr("Обычное окно"))
        self.platform.setItemText(1, self.tr("Без вывода на экран"))
        self.launch_button.setText(self.tr("Запустить Screph"))
        self.hint.setText(self.tr("Проверки выполняются в отдельном процессе Screph с указанными тестовыми данными."))
        set_compact_icon(self.copy_button, self.tr("Скопировать команду проверки статуса"), glyph="copy")

    def settings(self) -> LaunchSettings:
        return LaunchSettings(self.project_root, Path(self.config_edit.text()), Path(self.workspace_edit.text()),
                              Path(self.python_edit.text()), self.platform.currentData(), Path(self.models_edit.text()))

    def set_running(self, running: bool) -> None:
        for widget in (self.config_edit, self.workspace_edit, self.python_edit, self.models_edit, self.platform, self.launch_button):
            widget.setEnabled(not running)
