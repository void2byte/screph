"""
Вкладка настройки взаимодействия с IDE
"""

import os
import sys
import json
import logging
import subprocess
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QComboBox,
    QCheckBox,
    QPushButton,
    QGroupBox,
    QRadioButton,
    QFileDialog,
    QScrollArea,
    QLineEdit,
)
from PySide6.QtCore import Qt, Signal, QObject, QEvent

from gui.base_tab import BaseTab
from translation_manager import get_translation_manager
from settings_modules.settings_manager import SettingsManager
from ide_interaction.extensions import iter_code_mode_entries
from optional_features.codegen import is_codegen_mode_available
from utils.app_paths import get_runtime_file

# Импортируем взаимодействие с IDE
# sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# from ide_interaction.trae.from_savearea_to_trae import SaveAreaToTrae
# Модуль временно недоступен, используем заглушку
try:
    from ide_interaction.trae.from_savearea_to_trae import SaveAreaToTrae
except ImportError:
    # Создаем заглушку для отсутствующего класса
    class SaveAreaToTrae:
        def __init__(self, *args, **kwargs):
            pass

        def process_save_area(self, *args, **kwargs):
            return None


# Настройка логирования
logger = logging.getLogger(__name__)


class ElementSelectorSignalReceiver(QObject):
    """Класс для получения сигнала от ElementSelector"""

    def __init__(self, ide_interaction_tab):
        super().__init__()
        self.ide_interaction_tab = ide_interaction_tab
        self.trae_sender = SaveAreaToTrae()

    def handle_element_selected(self, element, label):
        """Обработчик сигнала выбора элемента

        Args:
            element: Выбранный элемент (ScreenArea)
            label: Метка элемента
        """
        logger.debug(
            f"Получен сигнал element_selected. Элемент: {element}, метка: {label}"
        )

        # Проверяем, нужно ли отправлять данные в IDE
        if not self.ide_interaction_tab.send_to_ide_enabled:
            logger.debug("Отправка в IDE отключена в настройках")
            return

        try:
            # Преобразуем элемент в JSON
            element_data = {
                "id": element.id if hasattr(element, "id") else 1,
                "x1": element.x1,
                "y1": element.y1,
                "x2": element.x2,
                "y2": element.y2,
                "width": element.width,
                "height": element.height,
                "label": label,
            }

            # Если выбрана отправка json
            if self.ide_interaction_tab.send_format == "json":
                # Отправляем JSON в IDE
                json_str = json.dumps(element_data, ensure_ascii=False, indent=4)

                # Выбираем IDE для отправки
                if self.ide_interaction_tab.selected_ide == "trae":
                    success = self.trae_sender.send_json(json_str)
                    if success:
                        logger.info(f"JSON успешно отправлен в Trae: {json_str}")
                    else:
                        logger.error("Не удалось отправить JSON в Trae")
                else:
                    logger.warning(
                        f"Выбранная IDE '{self.ide_interaction_tab.selected_ide}' не поддерживается"
                    )

            # Если выбрана отправка текста
            elif self.ide_interaction_tab.send_format == "text":
                # Формируем текст для отправки
                text = f"Элемент: {label}\n"
                text += f"Координаты: ({element.x1}, {element.y1}) - ({element.x2}, {element.y2})\n"
                text += f"Размеры: {element.width}x{element.height}"

                # Выбираем IDE для отправки
                if self.ide_interaction_tab.selected_ide == "trae":
                    success = self.trae_sender.send_prompt(text)
                    if success:
                        logger.info(f"Текст успешно отправлен в Trae: {text}")
                    else:
                        logger.error("Не удалось отправить текст в Trae")
                else:
                    logger.warning(
                        f"Выбранная IDE '{self.ide_interaction_tab.selected_ide}' не поддерживается"
                    )

            else:
                logger.warning(
                    f"Формат отправки '{self.ide_interaction_tab.send_format}' не поддерживается"
                )

        except Exception as e:
            logger.error(f"Ошибка при отправке данных в IDE: {str(e)}", exc_info=True)


class IdeInteractionTab(BaseTab):
    """Вкладка настройки взаимодействия с IDE"""

    def __init__(self, parent=None):
        super().__init__(parent)

        # Инициализация переменных
        self.settings_manager = SettingsManager.instance()
        self.selected_ide = self.settings_manager.get_setting(
            "ide.selected_ide", "trae", expected_type=str
        )
        self.send_to_ide_enabled = self.settings_manager.get_setting(
            "ide.send_to_ide_enabled", False, expected_type=bool
        )
        self.send_format = self.settings_manager.get_setting(
            "ide.send_format", "json", expected_type=str
        )
        self.button_width = 220
        self.code_mode = "pearai"
        self._codegen_mode_available = is_codegen_mode_available()
        self._signals_connected = False
        self._editor_groups = {}
        self.clickermann_guide_checkboxes = {}
        self.clickermann_guide_open_buttons = {}

        # Инициализируем UI
        self.setup_ui()

        # Создаем приемник сигналов
        self.signal_receiver = ElementSelectorSignalReceiver(self)

    def setup_ui(self):
        """Настройка интерфейса"""
        # Используем self.layout от BaseTab
        self.layout.setContentsMargins(0, 0, 0, 0)

        # Scroll area
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setSpacing(10)

        # Группа отправки выделений в IDE
        self.ide_group = QGroupBox(self.tr("Отправка выделений в IDE"))
        ide_layout = QVBoxLayout()

        # Создаем виджеты для выбора IDE
        self.ide_label = QLabel(self.tr("IDE для отправки выделений:"))
        self.ide_combo = QComboBox()
        self.ide_combo.addItem("Trae", "trae")
        self.ide_combo.addItem("WindSurf", "windsurf")

        # Добавляем виджеты в макет
        ide_layout.addWidget(self.ide_label)
        ide_layout.addWidget(self.ide_combo)

        # Кнопка настройки IDE
        self.setup_ide_button = QPushButton(self.tr("Настроить выбранную IDE"))
        self.setup_ide_button.setFixedWidth(self.button_width)
        ide_layout.addWidget(self.setup_ide_button)

        # Устанавливаем макет для группы
        self.ide_group.setLayout(ide_layout)

        # Группа настроек отправки данных
        self.send_group = QGroupBox(self.tr("Параметры отправки выделений"))
        send_layout = QVBoxLayout()

        # Чекбокс для включения/отключения отправки в IDE
        self.send_to_ide_checkbox = QCheckBox(
            self.tr("Отправлять данные о выделении в IDE")
        )
        self.send_to_ide_checkbox.setChecked(self.send_to_ide_enabled)

        # Радиокнопки для выбора формата отправки
        self.format_label = QLabel(self.tr("Формат отправки:"))
        self.json_radio = QRadioButton("JSON")
        self.text_radio = QRadioButton(self.tr("Текст"))

        # Устанавливаем радиокнопку по умолчанию
        if self.send_format == "json":
            self.json_radio.setChecked(True)
        else:
            self.text_radio.setChecked(True)

        # Компоновщик для радиокнопок
        format_layout = QHBoxLayout()
        format_layout.addWidget(self.format_label)
        format_layout.addWidget(self.json_radio)
        format_layout.addWidget(self.text_radio)

        # Добавляем виджеты в макет
        send_layout.addWidget(self.send_to_ide_checkbox)
        send_layout.addLayout(format_layout)

        # Устанавливаем макет для группы
        self.send_group.setLayout(send_layout)

        mode_layout = QHBoxLayout()
        self.code_mode_label = QLabel(self.tr("Редактор кода:"))
        self.code_mode_combo = QComboBox()
        stored_mode = self.settings_manager.get_setting("code.mode", "pearai")
        self.code_mode = str(stored_mode or "pearai")
        self._populate_code_mode_combo(self.code_mode)
        mode_layout.addWidget(self.code_mode_label)
        mode_layout.addWidget(self.code_mode_combo)
        mode_layout.addStretch()
        content_layout.addLayout(mode_layout)

        # Группа настроек PearAI
        self.pearai_group = QGroupBox(self.tr("Интеграция PearAI"))
        pearai_layout = QVBoxLayout()

        default_workspace = os.fspath(get_runtime_file("automation_runtime", "project"))

        pearai_exec_layout = QHBoxLayout()
        self.pearai_exec_label = QLabel(self.tr("Путь к PearAI:"))
        pearai_exec_path = self.settings_manager.get_setting(
            "pearai.executable_path", "", expected_type=str
        )
        self.pearai_exec_edit = QLineEdit(pearai_exec_path)
        self.pearai_exec_browse_btn = QPushButton(self.tr("Обзор..."))
        self.pearai_exec_browse_btn.setFixedWidth(self.button_width)
        pearai_exec_layout.addWidget(self.pearai_exec_label)
        pearai_exec_layout.addWidget(self.pearai_exec_edit)
        pearai_exec_layout.addWidget(self.pearai_exec_browse_btn)
        pearai_layout.addLayout(pearai_exec_layout)

        pearai_workspace_layout = QHBoxLayout()
        self.pearai_workspace_label = QLabel(self.tr("Workspace:"))
        pearai_workspace = self.settings_manager.get_setting(
            "pearai.workspace", default_workspace, expected_type=str
        )
        self.pearai_workspace_edit = QLineEdit(pearai_workspace)
        self.pearai_workspace_browse_btn = QPushButton(self.tr("Обзор..."))
        self.pearai_workspace_browse_btn.setFixedWidth(self.button_width)
        pearai_workspace_layout.addWidget(self.pearai_workspace_label)
        pearai_workspace_layout.addWidget(self.pearai_workspace_edit)
        pearai_workspace_layout.addWidget(self.pearai_workspace_browse_btn)
        pearai_layout.addLayout(pearai_workspace_layout)

        pearai_args_layout = QHBoxLayout()
        self.pearai_args_label = QLabel(self.tr("Доп. аргументы:"))
        pearai_args = self.settings_manager.get_setting(
            "pearai.extra_args", "", expected_type=str
        )
        self.pearai_args_edit = QLineEdit(pearai_args)
        pearai_args_layout.addWidget(self.pearai_args_label)
        pearai_args_layout.addWidget(self.pearai_args_edit)
        pearai_layout.addLayout(pearai_args_layout)

        self.pearai_consent_button = QPushButton(self.tr("Изменить согласие расширения"))
        self.pearai_consent_button.setFixedWidth(self.button_width)
        pearai_layout.addWidget(self.pearai_consent_button)

        self.pearai_group.setLayout(pearai_layout)

        # Группа настроек Codex VS Code
        self.codex_vscode_group = QGroupBox(self.tr("Интеграция Codex VS Code"))
        codex_vscode_layout = QVBoxLayout()

        codex_vscode_exec_layout = QHBoxLayout()
        self.codex_vscode_exec_label = QLabel(self.tr("Путь к VS Code:"))
        codex_vscode_exec_path = self.settings_manager.get_setting(
            "codex_vscode.executable_path", "", expected_type=str
        )
        self.codex_vscode_exec_edit = QLineEdit(codex_vscode_exec_path)
        self.codex_vscode_exec_browse_btn = QPushButton(self.tr("Обзор..."))
        self.codex_vscode_exec_browse_btn.setFixedWidth(self.button_width)
        codex_vscode_exec_layout.addWidget(self.codex_vscode_exec_label)
        codex_vscode_exec_layout.addWidget(self.codex_vscode_exec_edit)
        codex_vscode_exec_layout.addWidget(self.codex_vscode_exec_browse_btn)
        codex_vscode_layout.addLayout(codex_vscode_exec_layout)

        codex_vscode_workspace_layout = QHBoxLayout()
        self.codex_vscode_workspace_label = QLabel(self.tr("Workspace:"))
        codex_vscode_workspace = self.settings_manager.get_setting(
            "codex_vscode.workspace", default_workspace, expected_type=str
        )
        self.codex_vscode_workspace_edit = QLineEdit(codex_vscode_workspace)
        self.codex_vscode_workspace_browse_btn = QPushButton(self.tr("Обзор..."))
        self.codex_vscode_workspace_browse_btn.setFixedWidth(self.button_width)
        codex_vscode_workspace_layout.addWidget(self.codex_vscode_workspace_label)
        codex_vscode_workspace_layout.addWidget(self.codex_vscode_workspace_edit)
        codex_vscode_workspace_layout.addWidget(
            self.codex_vscode_workspace_browse_btn
        )
        codex_vscode_layout.addLayout(codex_vscode_workspace_layout)

        codex_vscode_args_layout = QHBoxLayout()
        self.codex_vscode_args_label = QLabel(self.tr("Доп. аргументы:"))
        codex_vscode_args = self.settings_manager.get_setting(
            "codex_vscode.extra_args", "", expected_type=str
        )
        self.codex_vscode_args_edit = QLineEdit(codex_vscode_args)
        codex_vscode_args_layout.addWidget(self.codex_vscode_args_label)
        codex_vscode_args_layout.addWidget(self.codex_vscode_args_edit)
        codex_vscode_layout.addLayout(codex_vscode_args_layout)

        self.codex_vscode_consent_button = QPushButton(
            self.tr("Изменить согласие расширения")
        )
        self.codex_vscode_consent_button.setFixedWidth(self.button_width)
        codex_vscode_layout.addWidget(self.codex_vscode_consent_button)

        self.codex_vscode_group.setLayout(codex_vscode_layout)

        # Группа настроек Screph Code
        self.codegen_group = QGroupBox(self.tr("Интеграция Screph Code"))
        codegen_layout = QVBoxLayout()

        codegen_project_layout = QHBoxLayout()
        self.codegen_project_label = QLabel(self.tr("Папка проектов:"))
        codegen_project_dir = self.settings_manager.get_setting(
            "codegen.project_dir",
            default_workspace,
            expected_type=str,
        )
        self.codegen_project_edit = QLineEdit(codegen_project_dir)
        self.codegen_project_browse_btn = QPushButton(self.tr("Обзор..."))
        self.codegen_project_browse_btn.setFixedWidth(self.button_width)
        codegen_project_layout.addWidget(self.codegen_project_label)
        codegen_project_layout.addWidget(self.codegen_project_edit)
        codegen_project_layout.addWidget(self.codegen_project_browse_btn)
        codegen_layout.addLayout(codegen_project_layout)

        codegen_output_layout = QHBoxLayout()
        self.codegen_output_label = QLabel(self.tr("Выходная папка:"))
        codegen_output_dir = self.settings_manager.get_setting(
            "codegen.output_dir", default_workspace, expected_type=str
        )
        self.codegen_output_edit = QLineEdit(codegen_output_dir)
        self.codegen_output_browse_btn = QPushButton(self.tr("Обзор..."))
        self.codegen_output_browse_btn.setFixedWidth(self.button_width)
        codegen_output_layout.addWidget(self.codegen_output_label)
        codegen_output_layout.addWidget(self.codegen_output_edit)
        codegen_output_layout.addWidget(self.codegen_output_browse_btn)
        codegen_layout.addLayout(codegen_output_layout)

        codegen_template_layout = QHBoxLayout()
        self.codegen_template_label = QLabel(self.tr("Шаблон промпта:"))
        codegen_template = self.settings_manager.get_setting(
            "codegen.prompt_template", "advanced_automation", expected_type=str
        )
        self.codegen_template_edit = QLineEdit(codegen_template)
        codegen_template_layout.addWidget(self.codegen_template_label)
        codegen_template_layout.addWidget(self.codegen_template_edit)
        codegen_layout.addLayout(codegen_template_layout)

        self.codegen_group.setLayout(codegen_layout)

        # Группа настроек Clickermann
        self.clickermann_group = QGroupBox(self.tr("Интеграция Clickermann"))
        clickermann_layout = QVBoxLayout()

        clickermann_exec_layout = QHBoxLayout()
        self.clickermann_exec_label = QLabel(self.tr("Путь к Clickermann:"))
        clickermann_exec_path = self.settings_manager.get_setting(
            "clickermann.executable_path", "", expected_type=str
        )
        self.clickermann_exec_edit = QLineEdit(clickermann_exec_path)
        self.clickermann_exec_browse_btn = QPushButton(self.tr("Обзор..."))
        self.clickermann_exec_browse_btn.setFixedWidth(self.button_width)
        clickermann_exec_layout.addWidget(self.clickermann_exec_label)
        clickermann_exec_layout.addWidget(self.clickermann_exec_edit)
        clickermann_exec_layout.addWidget(self.clickermann_exec_browse_btn)
        clickermann_layout.addLayout(clickermann_exec_layout)

        self.clickermann_guides_label = QLabel(
            self.tr("Отправляемые guide-файлы:")
        )
        clickermann_layout.addWidget(self.clickermann_guides_label)

        try:
            from ide_interaction.extensions.clickermann_integration.guide_config import (
                get_selected_guide_ids,
                iter_guide_specs,
            )

            selected_ids = set(get_selected_guide_ids(self.settings_manager))
            for spec in iter_guide_specs():
                row = QHBoxLayout()
                checkbox = QCheckBox(spec.label)
                checkbox.setChecked(spec.guide_id in selected_ids)
                button = QPushButton(self.tr("Показать в проводнике"))
                button.setFixedWidth(self.button_width)
                row.addWidget(checkbox, 1)
                row.addWidget(button)
                clickermann_layout.addLayout(row)
                self.clickermann_guide_checkboxes[spec.guide_id] = checkbox
                self.clickermann_guide_open_buttons[spec.guide_id] = button
        except Exception:
            self.clickermann_guides_missing_label = QLabel(
                self.tr("Guide-конфигурация Clickermann недоступна.")
            )
            clickermann_layout.addWidget(self.clickermann_guides_missing_label)

        clickermann_policy_layout = QHBoxLayout()
        self.clickermann_diagnostics_policy_label = QLabel(
            self.tr("Автодиагностика:")
        )
        self.clickermann_diagnostics_policy_combo = QComboBox()
        try:
            from ide_interaction.extensions.clickermann_integration.diagnostics import (
                get_clickermann_diagnostics_policy,
                iter_clickermann_diagnostics_policies,
            )

            current_policy = get_clickermann_diagnostics_policy(self.settings_manager)
            for key, label in iter_clickermann_diagnostics_policies():
                self.clickermann_diagnostics_policy_combo.addItem(
                    self.tr(label), key
                )
            policy_index = self.clickermann_diagnostics_policy_combo.findData(
                current_policy
            )
            if policy_index >= 0:
                self.clickermann_diagnostics_policy_combo.setCurrentIndex(policy_index)
        except Exception:
            self.clickermann_diagnostics_policy_combo.addItem(
                self.tr("Только при ошибке"), "error_only"
            )
        clickermann_policy_layout.addWidget(self.clickermann_diagnostics_policy_label)
        clickermann_policy_layout.addWidget(
            self.clickermann_diagnostics_policy_combo, 1
        )
        clickermann_layout.addLayout(clickermann_policy_layout)

        clickermann_runtime_fix_policy_layout = QHBoxLayout()
        self.clickermann_runtime_fix_policy_label = QLabel(
            self.tr("Автоконтекст Builder:")
        )
        self.clickermann_runtime_fix_policy_combo = QComboBox()
        try:
            from ide_interaction.extensions.clickermann_integration.diagnostics import (
                get_clickermann_runtime_fix_policy,
                iter_clickermann_runtime_fix_policies,
            )

            current_runtime_fix_policy = get_clickermann_runtime_fix_policy(
                self.settings_manager
            )
            for key, label in iter_clickermann_runtime_fix_policies():
                self.clickermann_runtime_fix_policy_combo.addItem(self.tr(label), key)
            policy_index = self.clickermann_runtime_fix_policy_combo.findData(
                current_runtime_fix_policy
            )
            if policy_index >= 0:
                self.clickermann_runtime_fix_policy_combo.setCurrentIndex(policy_index)
        except Exception:
            self.clickermann_runtime_fix_policy_combo.addItem(
                self.tr("Summary + bundle files"), "summary_and_files"
            )
        clickermann_runtime_fix_policy_layout.addWidget(
            self.clickermann_runtime_fix_policy_label
        )
        clickermann_runtime_fix_policy_layout.addWidget(
            self.clickermann_runtime_fix_policy_combo, 1
        )
        clickermann_layout.addLayout(clickermann_runtime_fix_policy_layout)

        clickermann_actions_layout = QHBoxLayout()
        self.clickermann_health_btn = QPushButton(self.tr("Проверить Clickermann"))
        self.clickermann_health_btn.setFixedWidth(self.button_width)
        clickermann_actions_layout.addWidget(self.clickermann_health_btn)
        clickermann_actions_layout.addStretch(1)
        clickermann_layout.addLayout(clickermann_actions_layout)

        self.clickermann_health_label = QLabel(
            self.tr("Статус Clickermann: проверка не выполнялась.")
        )
        self.clickermann_health_label.setWordWrap(True)
        clickermann_layout.addWidget(self.clickermann_health_label)

        self.clickermann_group.setLayout(clickermann_layout)

        # Группа для тестирования
        self.test_group = QGroupBox(self.tr("Тестирование"))
        test_layout = QVBoxLayout()

        # Кнопка для тестирования отправки
        self.test_send_button = QPushButton(self.tr("Протестировать отправку"))
        self.test_send_button.setFixedWidth(self.button_width)
        test_layout.addWidget(self.test_send_button)

        # Устанавливаем макет для группы
        self.test_group.setLayout(test_layout)

        self._editor_groups = {
            "pearai": self.pearai_group,
            "codex_vscode": self.codex_vscode_group,
            "codegen": self.codegen_group,
        }

        # Добавляем группы в content layout
        content_layout.addWidget(self.codegen_group)
        content_layout.addWidget(self.ide_group)
        content_layout.addWidget(self.pearai_group)
        content_layout.addWidget(self.codex_vscode_group)
        content_layout.addWidget(self.send_group)
        content_layout.addWidget(self.test_group)

        # Добавляем растягивающийся виджет
        content_layout.addStretch(1)

        # Завершаем scroll area
        scroll.setWidget(content)
        self.layout.addWidget(scroll)

        self.retranslate_ui()
        self.connect_signals()
        self._update_editor_settings_visibility()

    def _code_mode_base_entries(self) -> list[tuple[str, str]]:
        entries = [
            ("Trae", "trae"),
            ("PearAI", "pearai"),
            ("Codex VS Code", "codex_vscode"),
        ]
        if self._codegen_mode_available:
            entries.append(("Screph Code", "codegen"))
        return entries

    def _code_mode_badge(self, mode: str) -> str:
        normalized = str(mode or "").strip().lower()
        if normalized == "codegen":
            return self.tr("Встроенный")
        return self.tr("Внешний")

    def _format_code_mode_label(self, label: str, mode: str) -> str:
        base_label = str(label or mode or "").strip()
        if not base_label:
            base_label = str(mode or "").strip()
        return f"{base_label} [{self._code_mode_badge(mode)}]"

    def _populate_code_mode_combo(self, selected_mode: str | None = None) -> None:
        current_mode = str(selected_mode or self.code_mode or "pearai")
        self.code_mode_combo.blockSignals(True)
        self.code_mode_combo.clear()

        for label, mode in self._code_mode_base_entries():
            self.code_mode_combo.addItem(self._format_code_mode_label(label, mode), mode)

        for label, mode in iter_code_mode_entries():
            if self.code_mode_combo.findData(mode) < 0:
                self.code_mode_combo.addItem(
                    self._format_code_mode_label(label, mode), mode
                )

        mode_index = self.code_mode_combo.findData(current_mode)
        if mode_index < 0:
            fallback_mode = "pearai"
            fallback_index = self.code_mode_combo.findData(fallback_mode)
            if fallback_index < 0:
                fallback_index = 0
            mode_index = fallback_index
            fallback_data = self.code_mode_combo.itemData(mode_index)
            self.code_mode = str(fallback_data or fallback_mode)
            try:
                self.settings_manager.set_setting("code.mode", self.code_mode)
            except Exception:
                logger.exception("Не удалось обновить code.mode после удаления режима")
        if mode_index >= 0:
            self.code_mode_combo.setCurrentIndex(mode_index)
        self.code_mode_combo.blockSignals(False)

    def _update_editor_settings_visibility(self) -> None:
        current_mode = str(self.code_mode or "").strip().lower()
        for mode, group in self._editor_groups.items():
            if group is not None:
                available = mode != "codegen" or self._codegen_mode_available
                group.setVisible(available and mode == current_mode)

    def retranslate_ui(self):
        self.ide_group.setTitle(self.tr("Отправка выделений в IDE"))
        self.ide_label.setText(self.tr("IDE для отправки выделений:"))
        self.setup_ide_button.setText(self.tr("Настроить выбранную IDE"))
        self.send_group.setTitle(self.tr("Параметры отправки выделений"))
        self.send_to_ide_checkbox.setText(
            self.tr("Отправлять данные о выделении в IDE")
        )
        self.format_label.setText(self.tr("Формат отправки:"))
        self.text_radio.setText(self.tr("Текст"))
        self.test_group.setTitle(self.tr("Тестирование"))
        self.test_send_button.setText(self.tr("Протестировать отправку"))
        if hasattr(self, "pearai_group"):
            self.pearai_group.setTitle(self.tr("Интеграция PearAI"))
        # if hasattr(self, "pearai_enabled_checkbox"):
        #     self.pearai_enabled_checkbox.setText(self.tr("Включить интеграцию PearAI"))
        if hasattr(self, "pearai_exec_label"):
            self.pearai_exec_label.setText(self.tr("Путь к PearAI:"))
        if hasattr(self, "pearai_exec_browse_btn"):
            self.pearai_exec_browse_btn.setText(self.tr("Обзор..."))
        if hasattr(self, "pearai_workspace_label"):
            self.pearai_workspace_label.setText(self.tr("Workspace:"))
        if hasattr(self, "pearai_workspace_browse_btn"):
            self.pearai_workspace_browse_btn.setText(self.tr("Обзор..."))
        if hasattr(self, "pearai_args_label"):
            self.pearai_args_label.setText(self.tr("Доп. аргументы:"))
        if hasattr(self, "pearai_consent_button"):
            self.pearai_consent_button.setText(
                self.tr("Изменить согласие расширения")
            )
        if hasattr(self, "codex_vscode_group"):
            self.codex_vscode_group.setTitle(self.tr("Интеграция Codex VS Code"))
        if hasattr(self, "codex_vscode_exec_label"):
            self.codex_vscode_exec_label.setText(self.tr("Путь к VS Code:"))
        if hasattr(self, "codex_vscode_exec_browse_btn"):
            self.codex_vscode_exec_browse_btn.setText(self.tr("Обзор..."))
        if hasattr(self, "codex_vscode_workspace_label"):
            self.codex_vscode_workspace_label.setText(self.tr("Workspace:"))
        if hasattr(self, "codex_vscode_workspace_browse_btn"):
            self.codex_vscode_workspace_browse_btn.setText(self.tr("Обзор..."))
        if hasattr(self, "codex_vscode_args_label"):
            self.codex_vscode_args_label.setText(self.tr("Доп. аргументы:"))
        if hasattr(self, "codex_vscode_consent_button"):
            self.codex_vscode_consent_button.setText(
                self.tr("Изменить согласие расширения")
            )
        if hasattr(self, "code_mode_label"):
            self.code_mode_label.setText(self.tr("Редактор кода:"))
        if hasattr(self, "codegen_group"):
            self.codegen_group.setTitle(self.tr("Интеграция Screph Code"))
        if hasattr(self, "codegen_enabled_checkbox"):
            self.codegen_enabled_checkbox.setText(
                self.tr("Включить интеграцию Screph Code")
            )
        if hasattr(self, "codegen_project_label"):
            self.codegen_project_label.setText(self.tr("Папка проектов:"))
        if hasattr(self, "codegen_project_browse_btn"):
            self.codegen_project_browse_btn.setText(self.tr("Обзор..."))
        if hasattr(self, "codegen_output_label"):
            self.codegen_output_label.setText(self.tr("Выходная папка:"))
        if hasattr(self, "codegen_output_browse_btn"):
            self.codegen_output_browse_btn.setText(self.tr("Обзор..."))
        if hasattr(self, "codegen_template_label"):
            self.codegen_template_label.setText(self.tr("Шаблон промпта:"))
        if hasattr(self, "clickermann_group"):
            self.clickermann_group.setTitle(self.tr("Интеграция Clickermann"))
        if hasattr(self, "clickermann_exec_label"):
            self.clickermann_exec_label.setText(self.tr("Путь к Clickermann:"))
        if hasattr(self, "clickermann_exec_browse_btn"):
            self.clickermann_exec_browse_btn.setText(self.tr("Обзор..."))
        if hasattr(self, "clickermann_diagnostics_policy_label"):
            self.clickermann_diagnostics_policy_label.setText(
                self.tr("Автодиагностика:")
            )
        if hasattr(self, "clickermann_runtime_fix_policy_label"):
            self.clickermann_runtime_fix_policy_label.setText(
                self.tr("Автоконтекст Builder:")
            )
        if hasattr(self, "clickermann_health_btn"):
            self.clickermann_health_btn.setText(self.tr("Проверить Clickermann"))
        if hasattr(self, "clickermann_guides_label"):
            self.clickermann_guides_label.setText(
                self.tr("Отправляемые guide-файлы:")
            )
        if hasattr(self, "clickermann_health_label"):
            current = str(self.clickermann_health_label.text() or "").strip()
            if not current:
                self.clickermann_health_label.setText(
                    self.tr("Статус Clickermann: проверка не выполнялась.")
                )
        for button in getattr(self, "clickermann_guide_open_buttons", {}).values():
            try:
                button.setText(self.tr("Показать в проводнике"))
            except Exception:
                pass

        # Подключаем сигналы
        self.connect_signals()

    def connect_signals(self):
        """Подключение сигналов"""
        if self._signals_connected:
            return
        # Подключаем выбор IDE
        self.ide_combo.currentIndexChanged.connect(self.on_ide_changed)
        if hasattr(self, "code_mode_combo"):
            self.code_mode_combo.currentIndexChanged.connect(self.on_code_mode_changed)

        # Подключаем чекбокс отправки в IDE
        self.send_to_ide_checkbox.toggled.connect(self.on_send_to_ide_toggled)

        # Подключаем радиокнопки формата
        self.json_radio.toggled.connect(self.on_format_toggled)
        self.text_radio.toggled.connect(self.on_format_toggled)

        # Подключаем кнопку настройки IDE
        self.setup_ide_button.clicked.connect(self.on_setup_ide_clicked)

        # Подключаем кнопку тестирования
        self.test_send_button.clicked.connect(self.on_test_send_clicked)
        if hasattr(self, "pearai_exec_browse_btn"):
            self.pearai_exec_browse_btn.clicked.connect(
                self.on_pearai_exec_browse_clicked
            )
        if hasattr(self, "pearai_workspace_browse_btn"):
            self.pearai_workspace_browse_btn.clicked.connect(
                self.on_pearai_workspace_browse_clicked
            )
        # if hasattr(self, "pearai_enabled_checkbox"):
        #     self.pearai_enabled_checkbox.toggled.connect(
        #         self._sync_pearai_settings_to_manager
        #     )
        if hasattr(self, "pearai_exec_edit"):
            self.pearai_exec_edit.textChanged.connect(
                self._sync_pearai_settings_to_manager
            )
        if hasattr(self, "pearai_workspace_edit"):
            self.pearai_workspace_edit.textChanged.connect(
                self._sync_pearai_settings_to_manager
            )
        if hasattr(self, "pearai_args_edit"):
            self.pearai_args_edit.textChanged.connect(
                self._sync_pearai_settings_to_manager
            )
        if hasattr(self, "pearai_consent_button"):
            self.pearai_consent_button.clicked.connect(
                self.on_pearai_consent_clicked
            )
        if hasattr(self, "codex_vscode_exec_browse_btn"):
            self.codex_vscode_exec_browse_btn.clicked.connect(
                self.on_codex_vscode_exec_browse_clicked
            )
        if hasattr(self, "codex_vscode_workspace_browse_btn"):
            self.codex_vscode_workspace_browse_btn.clicked.connect(
                self.on_codex_vscode_workspace_browse_clicked
            )
        if hasattr(self, "codex_vscode_exec_edit"):
            self.codex_vscode_exec_edit.textChanged.connect(
                self._sync_codex_vscode_settings_to_manager
            )
        if hasattr(self, "codex_vscode_workspace_edit"):
            self.codex_vscode_workspace_edit.textChanged.connect(
                self._sync_codex_vscode_settings_to_manager
            )
        if hasattr(self, "codex_vscode_args_edit"):
            self.codex_vscode_args_edit.textChanged.connect(
                self._sync_codex_vscode_settings_to_manager
            )
        if hasattr(self, "codex_vscode_consent_button"):
            self.codex_vscode_consent_button.clicked.connect(
                self.on_codex_vscode_consent_clicked
            )
        # if hasattr(self, "codegen_enabled_checkbox"):
        #     self.codegen_enabled_checkbox.toggled.connect(
        #         self._sync_codegen_settings_to_manager
        #     )
        if hasattr(self, "codegen_project_edit"):
            self.codegen_project_edit.textChanged.connect(
                self._sync_codegen_settings_to_manager
            )
        if hasattr(self, "codegen_output_edit"):
            self.codegen_output_edit.textChanged.connect(
                self._sync_codegen_settings_to_manager
            )
        if hasattr(self, "codegen_template_edit"):
            self.codegen_template_edit.textChanged.connect(
                self._sync_codegen_settings_to_manager
            )
        if hasattr(self, "clickermann_exec_browse_btn"):
            self.clickermann_exec_browse_btn.clicked.connect(
                self.on_clickermann_exec_browse_clicked
            )
        if hasattr(self, "clickermann_health_btn"):
            self.clickermann_health_btn.clicked.connect(
                self.on_clickermann_health_check_clicked
            )
        if hasattr(self, "clickermann_diagnostics_policy_combo"):
            self.clickermann_diagnostics_policy_combo.currentIndexChanged.connect(
                self._sync_clickermann_settings_to_manager
            )
        if hasattr(self, "clickermann_runtime_fix_policy_combo"):
            self.clickermann_runtime_fix_policy_combo.currentIndexChanged.connect(
                self._sync_clickermann_settings_to_manager
            )
        if hasattr(self, "clickermann_exec_edit"):
            self.clickermann_exec_edit.textChanged.connect(
                self._sync_clickermann_settings_to_manager
            )
        for guide_id, checkbox in getattr(
            self, "clickermann_guide_checkboxes", {}
        ).items():
            checkbox.toggled.connect(self._sync_clickermann_settings_to_manager)
            button = getattr(self, "clickermann_guide_open_buttons", {}).get(guide_id)
            if button is not None:
                button.clicked.connect(
                    lambda _checked=False, _guide_id=guide_id: self.on_clickermann_open_guide_clicked(
                        _guide_id
                    )
                )
        self._signals_connected = True
        if hasattr(self, "codegen_project_browse_btn"):
            self.codegen_project_browse_btn.clicked.connect(
                self.on_codegen_project_browse_clicked
            )
        if hasattr(self, "codegen_output_browse_btn"):
            self.codegen_output_browse_btn.clicked.connect(
                self.on_codegen_output_browse_clicked
            )

    def on_ide_changed(self, index):
        """Обработчик изменения IDE

        Args:
            index: Индекс выбранного элемента
        """
        self.selected_ide = self.ide_combo.itemData(index)
        logger.info(f"Выбрана IDE: {self.selected_ide}")
        self._sync_ide_settings_to_manager()

    def on_send_to_ide_toggled(self, checked):
        """Обработчик переключения чекбокса отправки в IDE

        Args:
            checked: Состояние чекбокса
        """
        self.send_to_ide_enabled = checked
        logger.info(f"Отправка в IDE {'включена' if checked else 'отключена'}")
        self._sync_ide_settings_to_manager()

    def on_code_mode_changed(self, index):
        combo_text = self.code_mode_combo.currentText()
        combo_data = self.code_mode_combo.itemData(index)
        previous_mode = self.code_mode
        self.code_mode = combo_data
        logger.info(
            "IdeInteractionTab: Selected code mode changed from '%s' to '%s' (index=%s, text='%s', data='%s')",
            previous_mode,
            self.code_mode,
            index,
            combo_text,
            combo_data,
        )
        self._sync_code_mode_to_manager()
        self._update_editor_settings_visibility()
        logger.info(f"Выбран режим работы с кодом: {self.code_mode}")

    def on_format_toggled(self, checked):
        """Обработчик переключения формата отправки

        Args:
            checked: Состояние радиокнопки
        """
        if checked:
            # Определяем, какая радиокнопка активна
            if self.sender() == self.json_radio:
                self.send_format = "json"
            else:
                self.send_format = "text"

            logger.info(f"Выбран формат отправки: {self.send_format}")
            self._sync_ide_settings_to_manager()

    def on_setup_ide_clicked(self):
        """Обработчик нажатия кнопки настройки IDE"""
        try:
            if self.selected_ide == "trae":
                # Запускаем выбор окна
                from ide_interaction.trae.window_selector import run_window_selector

                run_window_selector()
                logger.info("Запущен выбор окна для Trae")
            else:
                logger.warning(f"Настройка IDE '{self.selected_ide}' не реализована")
        except Exception as e:
            logger.error(f"Ошибка при настройке IDE: {str(e)}", exc_info=True)

    def on_test_send_clicked(self):
        """Обработчик нажатия кнопки тестирования отправки"""
        try:
            # Создаем тестовый JSON или текст
            if self.send_format == "json":
                test_data = {
                    "id": 1,
                    "x1": 100,
                    "y1": 100,
                    "x2": 200,
                    "y2": 200,
                    "width": 100,
                    "height": 100,
                    "label": "Тестовый элемент",
                }
                test_content = json.dumps(test_data, ensure_ascii=False, indent=4)

                # Отправляем тестовый JSON
                if self.selected_ide == "trae":
                    trae_sender = SaveAreaToTrae()
                    success = trae_sender.send_json(test_content)
                    if success:
                        logger.info(f"Тестовый JSON успешно отправлен в Trae")
                    else:
                        logger.error("Не удалось отправить тестовый JSON в Trae")
                else:
                    logger.warning(
                        f"Выбранная IDE '{self.selected_ide}' не поддерживается"
                    )
            else:
                test_content = "Тестовый элемент\nКоординаты: (100, 100) - (200, 200)\nРазмеры: 100x100"

                # Отправляем тестовый текст
                if self.selected_ide == "trae":
                    trae_sender = SaveAreaToTrae()
                    success = trae_sender.send_prompt(test_content)
                    if success:
                        logger.info(f"Тестовый текст успешно отправлен в Trae")
                    else:
                        logger.error("Не удалось отправить тестовый текст в Trae")
                else:
                    logger.warning(
                        f"Выбранная IDE '{self.selected_ide}' не поддерживается"
                    )
        except Exception as e:
            logger.error(f"Ошибка при тестировании отправки: {str(e)}", exc_info=True)

    def on_pearai_exec_browse_clicked(self):
        try:
            file_path, _ = QFileDialog.getOpenFileName(
                self,
                self.tr("Выберите PearAI.exe"),
                "",
                "Executable Files (*.exe);;All Files (*)",
            )
            if file_path:
                self.pearai_exec_edit.setText(file_path)
        except Exception as e:
            logger.error(f"Ошибка выбора PearAI.exe: {str(e)}", exc_info=True)

    def on_pearai_workspace_browse_clicked(self):
        try:
            directory = QFileDialog.getExistingDirectory(
                self, self.tr("Выберите папку workspace")
            )
            if directory:
                self.pearai_workspace_edit.setText(directory)
        except Exception as e:
            logger.error(f"Ошибка выбора workspace: {str(e)}", exc_info=True)

    def on_pearai_consent_clicked(self):
        try:
            from ide_interaction.pearai.pearai_extension_dialog import (
                ask_pearai_bridge_consent,
            )
        except Exception as e:
            logger.error(f"Не удалось открыть диалог согласия: {str(e)}")
            return
        choice = ask_pearai_bridge_consent()
        if choice is None:
            return
        key = "pearai.bridge_extension_consent"
        value = "accepted" if choice else "declined"
        self.settings_manager.set_setting(key, value)

    def on_codex_vscode_exec_browse_clicked(self):
        try:
            file_path, _ = QFileDialog.getOpenFileName(
                self,
                self.tr("Выберите Code.exe или code.cmd"),
                "",
                "Executable Files (*.exe *.cmd);;All Files (*)",
            )
            if file_path:
                self.codex_vscode_exec_edit.setText(file_path)
        except Exception as e:
            logger.error(
                f"Ошибка выбора исполняемого файла VS Code: {str(e)}",
                exc_info=True,
            )

    def on_codex_vscode_workspace_browse_clicked(self):
        try:
            directory = QFileDialog.getExistingDirectory(
                self, self.tr("Выберите папку workspace")
            )
            if directory:
                self.codex_vscode_workspace_edit.setText(directory)
        except Exception as e:
            logger.error(
                f"Ошибка выбора workspace Codex VS Code: {str(e)}",
                exc_info=True,
            )

    def on_codex_vscode_consent_clicked(self):
        try:
            from ide_interaction.codex_vscode.codex_extension_dialog import (
                ask_codex_vscode_bridge_consent,
            )
        except Exception as e:
            logger.error(f"Не удалось открыть диалог согласия Codex VS Code: {str(e)}")
            return
        choice = ask_codex_vscode_bridge_consent()
        if choice is None:
            return
        key = "codex_vscode.bridge_extension_consent"
        value = "accepted" if choice else "declined"
        self.settings_manager.set_setting(key, value)

    def on_codegen_project_browse_clicked(self):
        try:
            directory = QFileDialog.getExistingDirectory(
                self, self.tr("Выберите папку проектов")
            )
            if directory:
                self.codegen_project_edit.setText(directory)
        except Exception as e:
            logger.error(
                f"Ошибка выбора папки проектов: {str(e)}", exc_info=True
            )

    def on_codegen_output_browse_clicked(self):
        try:
            directory = QFileDialog.getExistingDirectory(
                self, self.tr("Выберите выходную папку")
            )
            if directory:
                self.codegen_output_edit.setText(directory)
        except Exception as e:
            logger.error(
                f"Ошибка выбора выходной папки: {str(e)}", exc_info=True
            )

    def on_clickermann_exec_browse_clicked(self):
        try:
            file_path, _ = QFileDialog.getOpenFileName(
                self,
                self.tr("Выберите Clickermann.exe"),
                "",
                "Executable Files (*.exe);;All Files (*)",
            )
            if file_path:
                self.clickermann_exec_edit.setText(file_path)
        except Exception as e:
            logger.error(
                f"Ошибка выбора Clickermann.exe: {str(e)}", exc_info=True
            )

    def on_clickermann_open_guide_clicked(self, guide_id: str):
        try:
            from ide_interaction.extensions.clickermann_integration.guide_config import (
                iter_guide_specs,
            )

            for spec in iter_guide_specs():
                if spec.guide_id != guide_id:
                    continue
                self._open_path_in_explorer(spec.path)
                return
        except Exception as e:
            logger.error(
                f"Ошибка открытия guide-файла Clickermann: {str(e)}",
                exc_info=True,
            )

    def on_clickermann_health_check_clicked(self):
        try:
            self._sync_clickermann_settings_to_manager()
            from ide_interaction.extensions.clickermann_integration.diagnostics import (
                get_clickermann_health,
            )

            health = get_clickermann_health(self.settings_manager)
            executable = health.get("executable_path")
            selected = list(health.get("selected_guides") or [])
            missing = list(health.get("missing_guides") or [])
            policy = str(health.get("diagnostics_policy") or "").strip()
            runtime_fix_policy = str(health.get("runtime_fix_policy") or "").strip()
            parts = []
            if executable:
                parts.append(self.tr("exe найден"))
            else:
                parts.append(self.tr("exe не найден"))
            if policy:
                parts.append(self.tr("автодиагностика: ") + policy)
            if runtime_fix_policy:
                parts.append(self.tr("автоконтекст: ") + runtime_fix_policy)
            if selected:
                parts.append(
                    self.tr("guide-файлы: ") + ", ".join(str(item) for item in selected)
                )
            if missing:
                parts.append(
                    self.tr("отсутствуют: ") + ", ".join(str(item) for item in missing)
                )
            text = " | ".join(parts) if parts else self.tr("Нет данных диагностики")
            self.clickermann_health_label.setText(text)
            if bool(health.get("ok")):
                self.clickermann_health_label.setStyleSheet("color: green;")
            elif executable:
                self.clickermann_health_label.setStyleSheet("color: orange;")
            else:
                self.clickermann_health_label.setStyleSheet("color: red;")
        except Exception as e:
            logger.error(
                f"Ошибка проверки Clickermann: {str(e)}",
                exc_info=True,
            )
            if hasattr(self, "clickermann_health_label"):
                self.clickermann_health_label.setText(
                    self.tr(f"Ошибка проверки Clickermann: {e}")
                )
                self.clickermann_health_label.setStyleSheet("color: red;")

    def _open_path_in_explorer(self, path) -> None:
        try:
            target = os.fspath(path)
            if os.path.exists(target):
                subprocess.run(["explorer", "/select,", target], check=False)
        except Exception as e:
            logger.error(f"Ошибка открытия проводника: {str(e)}", exc_info=True)

    def _sync_pearai_settings_to_manager(self):
        try:
            if not self.settings_manager:
                return
            exec_path = (
                self.pearai_exec_edit.text().strip()
                if hasattr(self, "pearai_exec_edit")
                else ""
            )
            workspace = (
                self.pearai_workspace_edit.text().strip()
                if hasattr(self, "pearai_workspace_edit")
                else ""
            )
            extra_args = (
                self.pearai_args_edit.text().strip()
                if hasattr(self, "pearai_args_edit")
                else ""
            )
            logger.info(f"Синхронизация настроек PearAI: exec_path='{exec_path}', workspace='{workspace}', extra_args='{extra_args}'")
            # self.settings_manager.set_setting("pearai.enabled", enabled) # Удалено
            self.settings_manager.set_setting("pearai.executable_path", exec_path)
            self.settings_manager.set_setting("pearai.workspace", workspace)
            self.settings_manager.set_setting("pearai.extra_args", extra_args)
        except Exception as e:
            logger.error(f"Ошибка синхронизации настроек PearAI: {str(e)}", exc_info=True)

    def _sync_codex_vscode_settings_to_manager(self):
        try:
            if not self.settings_manager:
                return
            exec_path = (
                self.codex_vscode_exec_edit.text().strip()
                if hasattr(self, "codex_vscode_exec_edit")
                else ""
            )
            workspace = (
                self.codex_vscode_workspace_edit.text().strip()
                if hasattr(self, "codex_vscode_workspace_edit")
                else ""
            )
            extra_args = (
                self.codex_vscode_args_edit.text().strip()
                if hasattr(self, "codex_vscode_args_edit")
                else ""
            )
            logger.info(
                "Синхронизация настроек Codex VS Code: exec_path='%s', workspace='%s', extra_args='%s'",
                exec_path,
                workspace,
                extra_args,
            )
            self.settings_manager.set_setting(
                "codex_vscode.executable_path", exec_path
            )
            self.settings_manager.set_setting("codex_vscode.workspace", workspace)
            self.settings_manager.set_setting("codex_vscode.extra_args", extra_args)
        except Exception as e:
            logger.error(
                f"Ошибка синхронизации настроек Codex VS Code: {str(e)}",
                exc_info=True,
            )

    def _sync_codegen_settings_to_manager(self):
        try:
            if not self.settings_manager:
                return
            project_dir = (
                self.codegen_project_edit.text().strip()
                if hasattr(self, "codegen_project_edit")
                else ""
            )
            output_dir = (
                self.codegen_output_edit.text().strip()
                if hasattr(self, "codegen_output_edit")
                else ""
            )
            template = (
                self.codegen_template_edit.text().strip()
                if hasattr(self, "codegen_template_edit")
                else ""
            )
            logger.info(f"Синхронизация настроек Codegen: project_dir='{project_dir}', output_dir='{output_dir}', template='{template}'")
            # self.settings_manager.set_setting("codegen.enabled", enabled) # Удалено
            self.settings_manager.set_setting("codegen.project_dir", project_dir)
            self.settings_manager.set_setting("codegen.output_dir", output_dir)
            self.settings_manager.set_setting("codegen.prompt_template", template)
        except Exception as e:
            logger.error(
                f"Ошибка синхронизации настроек Codegen: {str(e)}", exc_info=True
            )

    def _sync_clickermann_settings_to_manager(self):
        try:
            if not self.settings_manager:
                return
            exec_path = (
                self.clickermann_exec_edit.text().strip()
                if hasattr(self, "clickermann_exec_edit")
                else ""
            )
            guide_ids = []
            for guide_id, checkbox in getattr(
                self, "clickermann_guide_checkboxes", {}
            ).items():
                try:
                    if checkbox.isChecked():
                        guide_ids.append(guide_id)
                except Exception:
                    continue
            diagnostics_policy = (
                str(self.clickermann_diagnostics_policy_combo.currentData() or "").strip()
                if hasattr(self, "clickermann_diagnostics_policy_combo")
                else "error_only"
            )
            runtime_fix_policy = (
                str(self.clickermann_runtime_fix_policy_combo.currentData() or "").strip()
                if hasattr(self, "clickermann_runtime_fix_policy_combo")
                else "summary_and_files"
            )
            self.settings_manager.set_setting("clickermann.executable_path", exec_path)
            self.settings_manager.set_setting(
                "clickermann.guide_ids_json",
                json.dumps(guide_ids, ensure_ascii=False),
            )
            self.settings_manager.set_setting(
                "clickermann.diagnostics_policy",
                diagnostics_policy or "error_only",
            )
            self.settings_manager.set_setting(
                "clickermann.runtime_fix_policy",
                runtime_fix_policy or "summary_and_files",
            )
        except Exception as e:
            logger.error(
                f"Ошибка синхронизации настроек Clickermann: {str(e)}",
                exc_info=True,
            )

    def _sync_ide_settings_to_manager(self):
        try:
            if not self.settings_manager:
                return
            self.settings_manager.set_setting("ide.selected_ide", self.selected_ide)
            self.settings_manager.set_setting(
                "ide.send_to_ide_enabled", bool(self.send_to_ide_enabled)
            )
            self.settings_manager.set_setting("ide.send_format", self.send_format)
        except Exception as e:
            logger.error(f"Ошибка синхронизации настроек IDE: {str(e)}", exc_info=True)

    def _sync_code_mode_to_manager(self):
        try:
            if not self.settings_manager:
                logger.error("IdeInteractionTab: Settings manager is None")
                return
            selected_mode = self.code_mode
            if hasattr(self, "code_mode_combo"):
                combo_index = self.code_mode_combo.currentIndex()
                combo_mode = self.code_mode_combo.itemData(combo_index)
                if combo_mode:
                    selected_mode = combo_mode
                else:
                    combo_text = self.code_mode_combo.currentText()
                    if combo_text:
                        selected_mode = combo_text.strip().lower()
            self.code_mode = str(selected_mode or "pearai")
            logger.info(
                "IdeInteractionTab: Syncing code mode '%s' to settings (combo_index=%s)",
                self.code_mode,
                self.code_mode_combo.currentIndex()
                if hasattr(self, "code_mode_combo")
                else None,
            )
            saved = self.settings_manager.set_setting("code.mode", self.code_mode)
            logger.info(
                "IdeInteractionTab: code.mode saved=%s current='%s'",
                saved,
                self.code_mode,
            )
            # saved_mode = self.settings_manager.get_setting("code.mode")
            # logger.info(f"IdeInteractionTab: Verify saved mode in settings: '{saved_mode}'")
        except Exception as e:
            logger.error(f"Ошибка синхронизации режима кода: {str(e)}", exc_info=True)

    # def connect_element_selector_signal(self):
    #     """Подключение сигнала элемент селектора

    #     Сигнал находится не в самом ElementSelector, а в ElementSelectorDialog,
    #     поэтому мы создаем глобальный обработчик, который будет слушать все сигналы
    #     от ElementSelectorDialog в приложении.
    #     """
    #     try:
    #         from PySide6.QtCore import QCoreApplication
    #         class ElementSelectorDialog: pass

    #         # Получаем экземпляр приложения
    #         app = QCoreApplication.instance()

    #         # Устанавливаем фильтр событий для перехвата сигналов от всех экземпляров ElementSelectorDialog
    #         def global_signal_handler(sender, signal, *args, **kwargs):
    #             # Проверяем, что сигнал от ElementSelectorDialog и это сигнал element_selected
    #             if isinstance(sender, ElementSelectorDialog) and signal == 'element_selected':
    #                 # Получаем аргументы сигнала (элемент и его тип)
    #                 if len(args) >= 2:
    #                     element, label = args[0], args[1]
    #                     # Вызываем наш обработчик
    #                     self.signal_receiver.handle_element_selected(element, label)
    #             return False

    #         # Устанавливаем функцию как глобальный обработчик сигналов
    #         # Это можно сделать с помощью установки кастомного обработчика для QApplication
    #         # Но для простоты, мы будем проверять после создания диалога выбора элементов

    #         # Вместо этого, мы модифицируем select_elements в ElementSelector,
    #         # чтобы он подключал наш обработчик к dialog.element_selected
    #         from screen_selector.element_selector import ElementSelector

    #         # Сохраняем оригинальный метод
    #         original_select_elements = ElementSelector.select_elements

    #         # Создаем модифицированный метод
    #         def patched_select_elements(self, *args, **kwargs):
    #             # Вызываем оригинальный метод
    #             result = original_select_elements(self, *args, **kwargs)

    #             # Если есть активный диалог, подключаем к нему наш обработчик
    #             if hasattr(self, 'dialog') and self.dialog is not None:
    #                 if hasattr(self.dialog, 'element_selected'):
    #                     self.dialog.element_selected.connect(self.signal_receiver.handle_element_selected)
    #                     logger.info("Сигнал element_selected от диалога подключен")
    #                 else:
    #                     logger.warning("Диалог не имеет сигнала element_selected")

    #             return result

    #         # Заменяем метод в ElementSelector
    #         ElementSelector.select_elements = patched_select_elements
    #         ElementSelector.signal_receiver = self.signal_receiver

    #         logger.info("Перехватчик сигналов элемент селектора установлен")
    #     except Exception as e:
    #         logger.error(f"Ошибка при подключении сигнала элемент селектора: {str(e)}", exc_info=True)

    def load_config(self, config_data):
        """Загрузка настроек из конфигурации

        Args:
            config_data: Словарь с настройками
        """
        try:
            # Проверяем наличие секции IDE_INTERACTION
            if "IDE_INTERACTION" in config_data:
                ide_config = config_data["IDE_INTERACTION"]

                # Загружаем настройки
                stored_selected_ide = self.settings_manager.get_setting(
                    "ide.selected_ide", "", expected_type=str
                )
                if stored_selected_ide:
                    self.selected_ide = stored_selected_ide
                elif "selected_ide" in ide_config:
                    self.selected_ide = ide_config["selected_ide"]

                index = self.ide_combo.findData(self.selected_ide)
                if index >= 0:
                    self.ide_combo.setCurrentIndex(index)

                stored_send_enabled = self.settings_manager.get_setting(
                    "ide.send_to_ide_enabled", None, expected_type=bool
                )
                if stored_send_enabled is None and "send_to_ide_enabled" in ide_config:
                    self.send_to_ide_enabled = ide_config["send_to_ide_enabled"]
                elif stored_send_enabled is not None:
                    self.send_to_ide_enabled = stored_send_enabled
                self.send_to_ide_checkbox.setChecked(self.send_to_ide_enabled)

                stored_send_format = self.settings_manager.get_setting(
                    "ide.send_format", "", expected_type=str
                )
                if stored_send_format:
                    self.send_format = stored_send_format
                elif "send_format" in ide_config:
                    self.send_format = ide_config["send_format"]

                if self.send_format == "json":
                    self.json_radio.setChecked(True)
                else:
                    self.text_radio.setChecked(True)

                # if "pearai_integration_enabled" in ide_config:
                #     self.pearai_enabled_checkbox.setChecked(
                #         bool(ide_config["pearai_integration_enabled"])
                #     )
                if "pearai_executable_path" in ide_config:
                    self.pearai_exec_edit.setText(ide_config["pearai_executable_path"])
                if "pearai_extra_args" in ide_config:
                    self.pearai_args_edit.setText(ide_config["pearai_extra_args"])
                if "codex_vscode_executable_path" in ide_config:
                    self.codex_vscode_exec_edit.setText(
                        ide_config["codex_vscode_executable_path"]
                    )
                if "codex_vscode_extra_args" in ide_config:
                    self.codex_vscode_args_edit.setText(
                        ide_config["codex_vscode_extra_args"]
                    )
                stored_code_mode = self.settings_manager.get_setting(
                    "code.mode", "", expected_type=str
                )
                if stored_code_mode:
                    self.code_mode = stored_code_mode
                elif "code_mode" in ide_config:
                    self.code_mode = ide_config["code_mode"]
                index = self.code_mode_combo.findData(self.code_mode)
                if index >= 0:
                    self.code_mode_combo.setCurrentIndex(index)
                # if "codegen_integration_enabled" in ide_config:
                #     self.codegen_enabled_checkbox.setChecked(
                #         bool(ide_config["codegen_integration_enabled"])
                #     )
                if "codegen_prompt_template" in ide_config:
                    self.codegen_template_edit.setText(
                        ide_config["codegen_prompt_template"]
                    )

            logger.debug("Настройки IDE загружены из конфигурации")
            self._sync_ide_settings_to_manager()
            self._sync_pearai_settings_to_manager()
            self._sync_codex_vscode_settings_to_manager()
            self._sync_codegen_settings_to_manager()
            self._sync_code_mode_to_manager()
            self._update_editor_settings_visibility()
        except Exception as e:
            logger.error(f"Ошибка при загрузке настроек IDE: {str(e)}", exc_info=True)

    def get_config(self):
        """Получение текущих настроек

        Returns:
            dict: Словарь с настройками
        """
        self._sync_pearai_settings_to_manager()
        self._sync_codex_vscode_settings_to_manager()
        self._sync_codegen_settings_to_manager()
        self._sync_clickermann_settings_to_manager()
        self._sync_code_mode_to_manager()
        self._sync_ide_settings_to_manager()
        return {
            "IDE_INTERACTION": {
                "selected_ide": self.selected_ide,
                "send_to_ide_enabled": self.send_to_ide_enabled,
                "send_format": self.send_format,
                "code_mode": self.code_mode,
                # "pearai_integration_enabled": bool(
                #     getattr(self, "pearai_enabled_checkbox", None)
                #     and self.pearai_enabled_checkbox.isChecked()
                # ),
                "pearai_executable_path": (
                    self.pearai_exec_edit.text().strip()
                    if hasattr(self, "pearai_exec_edit")
                    else ""
                ),
                "pearai_workspace": (
                    self.pearai_workspace_edit.text().strip()
                    if hasattr(self, "pearai_workspace_edit")
                    else ""
                ),
                "pearai_extra_args": (
                    self.pearai_args_edit.text().strip()
                    if hasattr(self, "pearai_args_edit")
                    else ""
                ),
                "codex_vscode_executable_path": (
                    self.codex_vscode_exec_edit.text().strip()
                    if hasattr(self, "codex_vscode_exec_edit")
                    else ""
                ),
                "codex_vscode_workspace": (
                    self.codex_vscode_workspace_edit.text().strip()
                    if hasattr(self, "codex_vscode_workspace_edit")
                    else ""
                ),
                "codex_vscode_extra_args": (
                    self.codex_vscode_args_edit.text().strip()
                    if hasattr(self, "codex_vscode_args_edit")
                    else ""
                ),
                # "codegen_integration_enabled": bool(
                #     getattr(self, "codegen_enabled_checkbox", None)
                #     and self.codegen_enabled_checkbox.isChecked()
                # ),
                "codegen_project_dir": (
                    self.codegen_project_edit.text().strip()
                    if hasattr(self, "codegen_project_edit")
                    else ""
                ),
                "codegen_output_dir": (
                    self.codegen_output_edit.text().strip()
                    if hasattr(self, "codegen_output_edit")
                    else ""
                ),
                "codegen_prompt_template": (
                    self.codegen_template_edit.text().strip()
                    if hasattr(self, "codegen_template_edit")
                    else ""
                ),
                "clickermann_executable_path": (
                    self.clickermann_exec_edit.text().strip()
                    if hasattr(self, "clickermann_exec_edit")
                    else ""
                ),
                "clickermann_diagnostics_policy": self.settings_manager.get_setting(
                    "clickermann.diagnostics_policy",
                    "error_only",
                    expected_type=str,
                ),
                "clickermann_runtime_fix_policy": self.settings_manager.get_setting(
                    "clickermann.runtime_fix_policy",
                    "summary_and_files",
                    expected_type=str,
                ),
                "clickermann_guide_ids_json": self.settings_manager.get_setting(
                    "clickermann.guide_ids_json", "[]", expected_type=str
                ),
            }
        }

    def retranslate_ui(self):
        """Обновление переводов интерфейса"""
        try:
            # Обновляем заголовки групп
            if hasattr(self, "ide_group"):
                self.ide_group.setTitle(self.tr("Отправка выделений в IDE"))
            if hasattr(self, "send_group"):
                self.send_group.setTitle(self.tr("Параметры отправки выделений"))
            if hasattr(self, "test_group"):
                self.test_group.setTitle(self.tr("Тестирование"))

            # Обновляем метки и кнопки
            if hasattr(self, "ide_label"):
                self.ide_label.setText(self.tr("IDE для отправки выделений:"))
            if hasattr(self, "setup_ide_button"):
                self.setup_ide_button.setText(self.tr("Настроить выбранную IDE"))
            if hasattr(self, "send_to_ide_checkbox"):
                self.send_to_ide_checkbox.setText(
                    self.tr("Отправлять данные о выделении в IDE")
                )
            if hasattr(self, "format_label"):
                self.format_label.setText(self.tr("Формат отправки:"))
            if hasattr(self, "text_radio"):
                self.text_radio.setText(self.tr("Текст"))
            if hasattr(self, "test_send_button"):
                self.test_send_button.setText(self.tr("Протестировать отправку"))
            if hasattr(self, "pearai_group"):
                self.pearai_group.setTitle(self.tr("Интеграция PearAI"))
            if hasattr(self, "pearai_exec_label"):
                self.pearai_exec_label.setText(self.tr("Путь к PearAI:"))
            if hasattr(self, "pearai_exec_browse_btn"):
                self.pearai_exec_browse_btn.setText(self.tr("Обзор..."))
            if hasattr(self, "pearai_workspace_label"):
                self.pearai_workspace_label.setText(self.tr("Workspace:"))
            if hasattr(self, "pearai_workspace_browse_btn"):
                self.pearai_workspace_browse_btn.setText(self.tr("Обзор..."))
            if hasattr(self, "pearai_args_label"):
                self.pearai_args_label.setText(self.tr("Доп. аргументы:"))
            if hasattr(self, "pearai_consent_button"):
                self.pearai_consent_button.setText(
                    self.tr("Изменить согласие расширения")
                )
            if hasattr(self, "codex_vscode_group"):
                self.codex_vscode_group.setTitle(
                    self.tr("Интеграция Codex VS Code")
                )
            if hasattr(self, "codex_vscode_exec_label"):
                self.codex_vscode_exec_label.setText(self.tr("Путь к VS Code:"))
            if hasattr(self, "codex_vscode_exec_browse_btn"):
                self.codex_vscode_exec_browse_btn.setText(self.tr("Обзор..."))
            if hasattr(self, "codex_vscode_workspace_label"):
                self.codex_vscode_workspace_label.setText(self.tr("Workspace:"))
            if hasattr(self, "codex_vscode_workspace_browse_btn"):
                self.codex_vscode_workspace_browse_btn.setText(self.tr("Обзор..."))
            if hasattr(self, "codex_vscode_args_label"):
                self.codex_vscode_args_label.setText(self.tr("Доп. аргументы:"))
            if hasattr(self, "codex_vscode_consent_button"):
                self.codex_vscode_consent_button.setText(
                    self.tr("Изменить согласие расширения")
                )
            if hasattr(self, "code_mode_label"):
                self.code_mode_label.setText(self.tr("Редактор кода:"))
            if hasattr(self, "code_mode_combo"):
                self._populate_code_mode_combo(self.code_mode)
            if hasattr(self, "codegen_group"):
                self.codegen_group.setTitle(self.tr("Интеграция Screph Code"))
            if hasattr(self, "codegen_enabled_checkbox"):
                self.codegen_enabled_checkbox.setText(
                    self.tr("Включить интеграцию Screph Code")
                )
            if hasattr(self, "codegen_project_label"):
                self.codegen_project_label.setText(self.tr("Папка проектов:"))
            if hasattr(self, "codegen_project_browse_btn"):
                self.codegen_project_browse_btn.setText(self.tr("Обзор..."))
            if hasattr(self, "codegen_output_label"):
                self.codegen_output_label.setText(self.tr("Выходная папка:"))
            if hasattr(self, "codegen_output_browse_btn"):
                self.codegen_output_browse_btn.setText(self.tr("Обзор..."))
            if hasattr(self, "codegen_template_label"):
                self.codegen_template_label.setText(self.tr("Шаблон промпта:"))
            if hasattr(self, "clickermann_group"):
                self.clickermann_group.setTitle(self.tr("Интеграция Clickermann"))
            if hasattr(self, "clickermann_exec_label"):
                self.clickermann_exec_label.setText(self.tr("Путь к Clickermann:"))
            if hasattr(self, "clickermann_exec_browse_btn"):
                self.clickermann_exec_browse_btn.setText(self.tr("Обзор..."))
            if hasattr(self, "clickermann_diagnostics_policy_label"):
                self.clickermann_diagnostics_policy_label.setText(
                    self.tr("Автодиагностика:")
                )
            if hasattr(self, "clickermann_runtime_fix_policy_label"):
                self.clickermann_runtime_fix_policy_label.setText(
                    self.tr("Автоконтекст Builder:")
                )
            if hasattr(self, "clickermann_health_btn"):
                self.clickermann_health_btn.setText(
                    self.tr("Проверить Clickermann")
                )
            if hasattr(self, "clickermann_guides_label"):
                self.clickermann_guides_label.setText(
                    self.tr("Отправляемые guide-файлы:")
                )
            if hasattr(self, "clickermann_health_label"):
                current = str(self.clickermann_health_label.text() or "").strip()
                if not current:
                    self.clickermann_health_label.setText(
                        self.tr("Статус Clickermann: проверка не выполнялась.")
                    )
            for button in getattr(self, "clickermann_guide_open_buttons", {}).values():
                try:
                    button.setText(self.tr("Показать в проводнике"))
                except Exception:
                    pass
            self._update_editor_settings_visibility()

            logger.debug("IDE interaction tab UI retranslated")

        except Exception as e:
            logger.error(f"Error retranslating IDE interaction tab UI: {e}")
