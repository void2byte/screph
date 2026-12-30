"""Capture a project file policy before publication or external execution."""

import logging

from PySide6.QtCore import QEvent, QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QGridLayout,
    QLabel, QToolButton, QVBoxLayout, QWidget,
)

from ide_interaction.agent_handoff_v2.project_file_policy import (
    PROJECT_FILE_CATEGORIES, normalize_project_file_policy,
)
from ide_interaction.settings_access import IDE_SETTINGS

logger = logging.getLogger(__name__)


class ProjectHandoffCancelled(Exception):
    """The user cancelled before any project handoff was prepared."""


class ProjectFilePolicyWidget(QWidget):
    """The same complete policy editor in settings and the handoff dialog."""

    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.mode_combo = QComboBox(self)
        self.mode_combo.setObjectName("projectHandoffFilePolicyCombo")
        for mode in ("originals", "all", "partial"):
            self.mode_combo.addItem("", mode)
        layout.addWidget(self.mode_combo)
        self.categories_widget = QWidget(self)
        self.categories_widget.setObjectName("projectHandoffCopyCategories")
        grid = QGridLayout(self.categories_widget)
        grid.setContentsMargins(0, 0, 0, 0)
        self.checkboxes = {}
        for index, category in enumerate(PROJECT_FILE_CATEGORIES):
            checkbox = QCheckBox(self.categories_widget)
            checkbox.setObjectName("copyProjectCategory_" + category)
            checkbox.toggled.connect(self.changed)
            self.checkboxes[category] = checkbox
            grid.addWidget(checkbox, index // 2, index % 2)
        layout.addWidget(self.categories_widget)
        self.categories_widget.hide()
        self.mode_combo.currentIndexChanged.connect(self._mode_changed)
        self.retranslate_ui()

    def _mode_changed(self):
        self.categories_widget.setVisible(self.mode_combo.currentData() == "partial")
        self.changed.emit()

    def policy(self):
        mode = self.mode_combo.currentData()
        categories = (list(PROJECT_FILE_CATEGORIES) if mode == "all" else
                      [key for key, box in self.checkboxes.items() if box.isChecked()] if mode == "partial" else [])
        return normalize_project_file_policy({"copy_categories": categories})

    def set_policy(self, value):
        policy = normalize_project_file_policy(value)
        categories = set(policy["copy_categories"])
        blockers = [QSignalBlocker(self.mode_combo), *(QSignalBlocker(box) for box in self.checkboxes.values())]
        mode = "originals" if not categories else "all" if categories == set(PROJECT_FILE_CATEGORIES) else "partial"
        self.mode_combo.setCurrentIndex(self.mode_combo.findData(mode))
        for key, box in self.checkboxes.items():
            box.setChecked(key in categories)
        self.categories_widget.setVisible(mode == "partial")
        del blockers

    def retranslate_ui(self):
        self.mode_combo.setItemText(0, self.tr("Исходные файлы — без копирования"))
        self.mode_combo.setItemText(1, self.tr("Создать полную копию"))
        self.mode_combo.setItemText(2, self.tr("Копировать выбранные категории"))
        labels = {
            "project_document": self.tr("Разметка и структура проекта"),
            "images": self.tr("Изображения и шаблоны"),
            "cv_results": self.tr("Результаты обработки"),
            "cv_code": self.tr("Код обработки и его ресурсы"),
            "guides": self.tr("Документация и инструкции"),
            "models": self.tr("Модели распознавания"),
            "runtime": self.tr("Настройки окружения и зависимости"),
            "task_context": self.tr("Материалы задания"),
        }
        for key, box in self.checkboxes.items():
            box.setText(labels[key])
        self.checkboxes["project_document"].setToolTip(self.tr("Разметка, связи и параметры хранятся вместе в одном документе проекта."))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()


class ProjectHandoffChoiceDialog(QDialog):
    def __init__(self, default_policy: dict, parent=None):
        super().__init__(parent)
        self.selected_policy = None
        self.setObjectName("projectHandoffChoiceDialog")
        layout = QVBoxLayout(self)
        self.description = QLabel(self)
        self.description.setWordWrap(True)
        layout.addWidget(self.description)
        self.policy_editor = ProjectFilePolicyWidget(self)
        self.policy_editor.set_policy(default_policy)
        layout.addWidget(self.policy_editor)
        self.policy_editor.mode_combo.currentIndexChanged.connect(self._resize_to_content)
        self.details_toggle = QToolButton(self)
        self.details_toggle.setObjectName("projectHandoffDetailsToggle")
        self.details_toggle.setCheckable(True)
        self.details_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.details_toggle.setArrowType(Qt.ArrowType.RightArrow)
        layout.addWidget(self.details_toggle)
        self.details = QLabel(self)
        self.details.setWordWrap(True)
        self.details.setObjectName("projectHandoffDetails")
        self.details.hide()
        layout.addWidget(self.details)
        self.details_toggle.toggled.connect(self._toggle_details)
        self.remember_checkbox = QCheckBox(self)
        self.remember_checkbox.setObjectName("rememberProjectHandoffChoice")
        layout.addWidget(self.remember_checkbox)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        self.continue_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.continue_button.setObjectName("handoffContinueButton")
        self.continue_button.setDefault(True)
        self.cancel_button = self.buttons.button(QDialogButtonBox.StandardButton.Cancel)
        self.buttons.accepted.connect(self._choose)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.retranslate_ui()

    def _choose(self):
        self.selected_policy = self.policy_editor.policy()
        self.accept()

    def _toggle_details(self, expanded):
        self.details.setVisible(expanded)
        self.details_toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self._resize_to_content()

    def _resize_to_content(self):
        hint = self.sizeHint()
        width = min(hint.width(), self.screen().availableGeometry().width() - 40)
        self.resize(width, max(hint.height(), self.layout().totalHeightForWidth(width)))

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Передача проекта в Код и IDE"))
        self.description.setText(self.tr("Выберите, какие данные передать как исходные, а какие скопировать."))
        self.policy_editor.retranslate_ui()
        self.details_toggle.setText(self.tr("Как работают эти варианты"))
        self.details.setText(self.tr(
            "Исходные файлы: агент Кода и созданная программа могут изменять сам проект, "
            "включая разметку и кадры. Одновременные изменения в Screph могут конфликтовать.\n\n"
            "Полная копия: передаваемые данные копируются. Изменения не возвращаются в оригинал "
            "автоматически; копирование требует дополнительного места и времени.\n\n"
            "Выбранные категории: отмеченные данные копируются, остальные остаются общими с проектом. "
            "Изменения копий автоматически не возвращаются в оригиналы.\n\n"
            "Выбор по умолчанию и показ этого окна можно изменить в настройках «Код и IDE»."))
        self.remember_checkbox.setText(self.tr("Запомнить выбор и не показывать больше"))
        self.continue_button.setText(self.tr("Продолжить"))
        self.cancel_button.setText(self.tr("Отмена"))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()


def choose_project_file_policy(settings_manager, parent=None) -> dict | None:
    """Return a detached policy, or None on cancellation or unreadable preferences."""
    context = "ProjectHandoffChoice"
    try:
        policy = normalize_project_file_policy(IDE_SETTINGS.load(
            settings_manager, key="agent_handoff.project_file_policy", context=context, raise_on_error=True))
        ask = IDE_SETTINGS.load(
            settings_manager, key="agent_handoff.ask_project_file_policy", context=context, raise_on_error=True)
        if type(ask) is not bool:
            raise ValueError("Invalid project handoff dialog preference")
    except Exception:
        logger.exception("Project handoff stopped because its preferences could not be read")
        return None
    if not ask:
        return policy
    dialog = ProjectHandoffChoiceDialog(policy, parent)
    try:
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        policy = normalize_project_file_policy(dialog.selected_policy)
        if dialog.remember_checkbox.isChecked():
            if IDE_SETTINGS.save(settings_manager, key="agent_handoff.project_file_policy", value=policy, context=context):
                IDE_SETTINGS.save(settings_manager, key="agent_handoff.ask_project_file_policy", value=False, context=context)
        return policy
    finally:
        dialog.deleteLater()
