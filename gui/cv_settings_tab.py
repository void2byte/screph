"""
Вкладка настроек CV — параметры обработки изображений и редактор промптов.
"""

import importlib
import importlib.util
import logging
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSpinBox,
    QComboBox,
    QCheckBox,
    QPushButton,
    QGroupBox,
    QFileDialog,
    QColorDialog,
    QMessageBox,
    QScrollArea,
    QTabWidget,
    QTextEdit,
    QFormLayout,
    QSizePolicy,
)
from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtGui import QColor

from gui.base_tab import BaseTab
from gui.llm_settings import PROVIDER_MODELS as GUI_PROVIDER_MODELS, OLLAMA_VISION_MODELS

try:
    from secrets_config import get_secret, set_secret

    _SECRETS_AVAILABLE = True
except ImportError:
    _SECRETS_AVAILABLE = False

try:
    from vision.auto_tune.config import get_config, set_config, TuningMode

    _CONFIG_AVAILABLE = True
except ImportError:
    _CONFIG_AVAILABLE = False

if TYPE_CHECKING:
    from settings_modules.settings_manager import SettingsManager

logger = logging.getLogger(__name__)


def _load_cv_subtab_class(module_name: str, class_name: str):
    module_path = Path(__file__).resolve().parent / "cv_settings_tab" / module_name
    try:
        if module_path.exists():
            spec = importlib.util.spec_from_file_location(
                f"cv_settings_{class_name}", module_path
            )
            if spec and spec.loader:
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                return getattr(module, class_name, None)

        module = importlib.import_module(
            f"gui.cv_settings_tab.{Path(module_name).stem}"
        )
        return getattr(module, class_name, None)
    except Exception as e:
        logger.error(f"Error loading {class_name}: {e}")
        return None


class CVSettingsTab(BaseTab):
    """Вкладка настроек CV и редактора промптов."""

    settings_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)

        # Получаем SettingsManager
        try:
            from settings_modules.settings_manager import SettingsManager

            manager_factory = getattr(SettingsManager, "instance", None)
            self.settings_manager = (
                manager_factory() if callable(manager_factory) else SettingsManager()
            )
        except ImportError:
            self.settings_manager = None
            logger.warning("SettingsManager not available")

        self._loading_autotune_settings = False
        self._linked_llm_settings_connected = False

        self._setup_ui()
        self._connect_signals()
        self._load_settings()

    def _setup_ui(self):
        """Создание интерфейса с прокруткой."""
        # Используем layout от BaseTab, очищаем margins
        self.layout.setContentsMargins(0, 0, 0, 0)

        self.main_tabs = QTabWidget()
        self.layout.addWidget(self.main_tabs)

        self.settings_tab = QWidget()
        settings_layout = QVBoxLayout(self.settings_tab)
        settings_layout.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        content = QWidget()
        self.content_layout = QVBoxLayout(content)
        self.content_layout.setContentsMargins(12, 12, 12, 12)
        self.content_layout.setSpacing(8)

        # === Группа: Поведение ===
        self._create_behavior_group()

        # === Группа: Отображение ===
        self._create_display_group()

        # === Группа: Auto-Tune / LLM ===
        self._create_autotune_group()

        # === Группа: OCR Settings ===
        self._create_ocr_group()

        # === Группа: Сброс настроек ===
        self._create_reset_group()

        # === Группа: Редактор промптов ===
        self._create_prompts_editor_group()

        self.content_layout.addStretch(1)
        scroll.setWidget(content)
        settings_layout.addWidget(scroll)
        self.main_tabs.addTab(self.settings_tab, self.tr("Настройки CV"))

        models_tab_class = _load_cv_subtab_class("models_tab.py", "SamModelsTab")
        self.models_tab = None
        if models_tab_class:
            self.models_tab = models_tab_class(self.settings_manager, parent=self)
            self.main_tabs.addTab(
                self.models_tab, self.models_tab.tr("Управление моделями")
            )

        omniparser_tab_class = _load_cv_subtab_class(
            "omniparser_models_tab.py", "OmniParserModelsTab"
        )
        self.omniparser_tab = None
        if omniparser_tab_class:
            self.omniparser_tab = omniparser_tab_class(parent=self)
            self.main_tabs.addTab(
                self.omniparser_tab, self.omniparser_tab.tr("Модели OmniParser")
            )

        capture_settings_tab_class = _load_cv_subtab_class(
            "capture_settings_tab.py", "CaptureSettingsTab"
        )
        self.capture_settings_tab = None
        if capture_settings_tab_class:
            self.capture_settings_tab = capture_settings_tab_class(
                self.settings_manager, parent=self
            )
            if hasattr(self.capture_settings_tab, "settings_changed"):
                self.capture_settings_tab.settings_changed.connect(
                    self.settings_changed.emit
                )
            self.main_tabs.addTab(
                self.capture_settings_tab,
                self.capture_settings_tab.tr("Настройки захвата"),
            )

        pipeline_settings_tab_class = _load_cv_subtab_class(
            "pipeline_settings_tab.py", "PipelineMethodFlowSettingsTab"
        )
        self.pipeline_settings_tab = None
        if pipeline_settings_tab_class:
            self.pipeline_settings_tab = pipeline_settings_tab_class(self.settings_manager, parent=self)
            if hasattr(self.pipeline_settings_tab, "settings_changed"):
                self.pipeline_settings_tab.settings_changed.connect(self.settings_changed.emit)
            self.main_tabs.addTab(
                self.pipeline_settings_tab, self.pipeline_settings_tab.tr("Пайплайн / Method Flow")
            )

    def _create_behavior_group(self):
        """Группа настроек поведения."""
        group = QGroupBox(self.tr("Поведение"))
        layout = QFormLayout()
        layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)

        self.cv_auto_apply_chk = QCheckBox(self.tr("Авто-применение при смене режима"))
        self.cv_auto_apply_chk.setToolTip(
            self.tr("Автоматически запускать алгоритм при переключении режима")
        )
        self.cv_auto_apply_chk.setChecked(True)
        layout.addRow("", self.cv_auto_apply_chk)

        self.cv_live_preview_default_chk = QCheckBox(
            self.tr("Live Preview по умолчанию")
        )
        self.cv_live_preview_default_chk.setToolTip(
            self.tr("Всегда включать live preview при старте")
        )
        self.cv_live_preview_default_chk.setChecked(True)
        layout.addRow("", self.cv_live_preview_default_chk)

        self.cv_save_history_chk = QCheckBox(self.tr("Сохранять историю параметров"))
        self.cv_save_history_chk.setToolTip(
            self.tr("Запоминать последние наборы параметров")
        )
        self.cv_save_history_chk.setChecked(False)
        layout.addRow("", self.cv_save_history_chk)

        self.cv_save_results_data_chk = QCheckBox(
            self.tr("Сохранять данные результатов")
        )
        self.cv_save_results_data_chk.setToolTip(
            self.tr("Сохранять метрики и OCR-текст в проект и историю результатов")
        )
        self.cv_save_results_data_chk.setChecked(True)
        layout.addRow("", self.cv_save_results_data_chk)

        self.cv_confirm_reset_chk = QCheckBox(
            self.tr("Подтверждение при заводском сбросе")
        )
        self.cv_confirm_reset_chk.setToolTip(
            self.tr("Показывать диалог подтверждения перед сбросом")
        )
        self.cv_confirm_reset_chk.setChecked(True)
        layout.addRow("", self.cv_confirm_reset_chk)

        group.setLayout(layout)
        self.content_layout.addWidget(group)

    def _create_display_group(self):
        """Группа настроек отображения."""
        group = QGroupBox(self.tr("Отображение"))
        layout = QFormLayout()
        layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)

        # Размер превью
        self.cv_preview_size_label = QLabel(self.tr("Размер превью (px):"))
        self.cv_preview_size_spin = QSpinBox()
        self.cv_preview_size_spin.setRange(100, 800)
        self.cv_preview_size_spin.setValue(300)
        self.cv_preview_size_spin.setToolTip(
            self.tr("Максимальный размер миниатюры в пикселях")
        )
        layout.addRow(self.cv_preview_size_label, self.cv_preview_size_spin)

        # Цвет overlay
        self.cv_default_color_label = QLabel(self.tr("Цвет overlay:"))
        self.cv_default_color_btn = QPushButton(self.tr("🎨 Выбрать"))
        self.cv_default_color_btn.setToolTip(self.tr("Дефолтный цвет маски overlay"))
        self.cv_default_color_btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self._cv_default_overlay_color = (0, 255, 0)
        layout.addRow(self.cv_default_color_label, self.cv_default_color_btn)

        # Прозрачность
        self.cv_default_alpha_label = QLabel(self.tr("Прозрачность:"))
        self.cv_default_alpha_spin = QSpinBox()
        self.cv_default_alpha_spin.setRange(0, 255)
        self.cv_default_alpha_spin.setValue(128)
        self.cv_default_alpha_spin.setToolTip(
            self.tr("Дефолтная прозрачность overlay (0-255)")
        )
        layout.addRow(self.cv_default_alpha_label, self.cv_default_alpha_spin)

        self.cv_show_metrics_chk = QCheckBox(self.tr("Показывать метрики"))
        self.cv_show_metrics_chk.setToolTip(
            self.tr("Отображать информацию о сегментах")
        )
        self.cv_show_metrics_chk.setChecked(True)
        layout.addRow("", self.cv_show_metrics_chk)

        group.setLayout(layout)
        self.content_layout.addWidget(group)

    def _create_autotune_group(self):
        """Группа настроек Auto-Tune/LLM."""
        group = QGroupBox(self.tr("Auto-Tune / LLM"))
        layout = QFormLayout()
        layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)

        self.cv_autotune_sync_label = QLabel(
            self.tr(
                "Эти CV-настройки синхронизированы с вкладкой 'Настройки LLM'. "
                "Здесь отдельно настраиваются AI выбор метода и автоподбор параметров."
            )
        )
        self.cv_autotune_sync_label.setWordWrap(True)
        self.cv_autotune_sync_label.setStyleSheet("color: #888;")
        layout.addRow("", self.cv_autotune_sync_label)

        self.cv_method_selection_title_label = QLabel(
            self.tr("Сценарий 1: автовыбор метода")
        )
        self.cv_method_selection_title_label.setStyleSheet("font-weight: 600;")
        layout.addRow("", self.cv_method_selection_title_label)

        self.cv_delegate_algo_chk = QCheckBox(
            self.tr("AI выбирать метод перед подбором параметров")
        )
        self.cv_delegate_algo_chk.setToolTip(
            self.tr(
                "Включает сценарий, где система сначала выбирает подходящий CV-метод, "
                "а затем подбирает параметры для него."
            )
        )
        layout.addRow("", self.cv_delegate_algo_chk)

        self.cv_params_tuning_title_label = QLabel(
            self.tr("Сценарий 2: автоподбор параметров")
        )
        self.cv_params_tuning_title_label.setStyleSheet("font-weight: 600;")
        layout.addRow("", self.cv_params_tuning_title_label)

        self.cv_tuning_mode_label = QLabel(
            self.tr("Режим подбора параметров:")
        )
        self.cv_tuning_mode_combo = QComboBox()
        self.cv_tuning_mode_combo.addItem(
            "📊 " + self.tr("Только эвристики"), "heuristic"
        )
        self.cv_tuning_mode_combo.addItem("✨ " + self.tr("Только LLM"), "llm_only")
        self.cv_tuning_mode_combo.addItem(
            "📊 + LLM " + self.tr("(комбинированный)"), "llm_assisted"
        )
        self.cv_tuning_mode_combo.setToolTip(
            self.tr(
                "Определяет, как подбираются параметры для уже выбранного метода: "
                "только эвристики, только LLM или их комбинация."
            )
        )
        layout.addRow(self.cv_tuning_mode_label, self.cv_tuning_mode_combo)

        self.cv_llm_provider_label = QLabel(self.tr("Провайдер CV модели:"))
        self.cv_llm_provider_combo = QComboBox()
        self.cv_llm_provider_combo.addItem("OpenAI", "openai")
        self.cv_llm_provider_combo.addItem("Anthropic", "anthropic")
        self.cv_llm_provider_combo.addItem("Google Gemini", "gemini")
        self.cv_llm_provider_combo.addItem("🦙 Ollama (локально)", "local")
        layout.addRow(self.cv_llm_provider_label, self.cv_llm_provider_combo)

        self.cv_llm_model_label = QLabel(self.tr("Модель для CV:"))
        self.cv_llm_model_combo = QComboBox()
        self.cv_llm_model_combo.setMinimumContentsLength(28)
        layout.addRow(self.cv_llm_model_label, self.cv_llm_model_combo)

        self.cv_llm_model_status_label = QLabel("")
        self.cv_llm_model_status_label.setWordWrap(True)
        self.cv_llm_model_status_label.setStyleSheet("color: #888;")
        layout.addRow("", self.cv_llm_model_status_label)

        self.cv_include_full_context_chk = QCheckBox(
            self.tr("Отправлять основное изображение как контекст к ROI")
        )
        self.cv_include_full_context_chk.setToolTip(
            self.tr(
                "Когда выбрана область, дополнительно отправлять в LLM полное исходное изображение как контекст сцены."
            )
        )
        self.cv_include_full_context_chk.setChecked(False)
        layout.addRow("", self.cv_include_full_context_chk)

        self.cv_autotune_timeout_label = QLabel(self.tr("Таймаут auto-tune (сек):"))
        self.cv_autotune_timeout_spin = QSpinBox()
        self.cv_autotune_timeout_spin.setRange(5, 120)
        self.cv_autotune_timeout_spin.setValue(30)
        self.cv_autotune_timeout_spin.setToolTip(
            self.tr("Максимальное время работы автоподбора")
        )
        layout.addRow(self.cv_autotune_timeout_label, self.cv_autotune_timeout_spin)

        self.cv_show_llm_debug_chk = QCheckBox(self.tr("Показывать LLM debug панель"))
        self.cv_show_llm_debug_chk.setToolTip(
            self.tr("Отображать запросы и ответы LLM")
        )
        self.cv_show_llm_debug_chk.setChecked(False)
        layout.addRow("", self.cv_show_llm_debug_chk)

        group.setLayout(layout)
        self.content_layout.addWidget(group)

    def _create_ocr_group(self):
        """Группа настроек OCR."""
        group = QGroupBox(self.tr("OCR и Распознавание текста"))
        layout = QFormLayout()
        layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)

        # Путь к Tesseract
        self.ocr_tesseract_path_label = QLabel(self.tr("Путь к Tesseract:"))
        path_layout = QHBoxLayout()
        self.ocr_tesseract_path_edit = QLineEdit()
        self.ocr_tesseract_path_edit.setPlaceholderText(
            "C:\\Program Files\\Tesseract-OCR\\tesseract.exe"
        )
        self.ocr_tesseract_path_btn = QPushButton("...")
        self.ocr_tesseract_path_btn.setFixedWidth(30)
        self.ocr_tesseract_path_btn.setToolTip(self.tr("Выбрать файл tesseract.exe"))
        path_layout.addWidget(self.ocr_tesseract_path_edit)
        path_layout.addWidget(self.ocr_tesseract_path_btn)
        layout.addRow(self.ocr_tesseract_path_label, path_layout)

        # Проверка Tesseract
        check_layout = QHBoxLayout()
        self.ocr_check_btn = QPushButton(self.tr("🔍 Проверить"))
        self.ocr_check_btn.setToolTip(
            self.tr("Проверить доступность Tesseract и показать версию")
        )
        self.ocr_status_label = QLabel("")
        self.ocr_status_label.setStyleSheet("color: gray; font-size: 10pt;")
        check_layout.addWidget(self.ocr_check_btn)
        check_layout.addWidget(self.ocr_status_label, 1)
        layout.addRow("", check_layout)

        # Язык
        self.ocr_lang_label = QLabel(self.tr("Языки (через + / auto):"))
        self.ocr_lang_edit = QLineEdit()
        self.ocr_lang_edit.setPlaceholderText("eng")
        self.ocr_lang_edit.setToolTip(
            self.tr(
                "Коды языков, установленных в Tesseract (например: eng+rus). "
                "Используйте auto для автоопределения script/языка через Tesseract OSD."
            )
        )
        layout.addRow(self.ocr_lang_label, self.ocr_lang_edit)

        self.cv_save_ocr_images_chk = QCheckBox(self.tr("Сохранять изображения OCR"))
        self.cv_save_ocr_images_chk.setToolTip(
            self.tr("Сохранять результат OCR как изображение в результаты и инфопанель")
        )
        self.cv_save_ocr_images_chk.setChecked(False)
        layout.addRow("", self.cv_save_ocr_images_chk)

        # Информация об установке
        help_label = QLabel(
            self.tr(
                "📌 <b>Установка Tesseract:</b><br>"
                '1. Скачайте с <a href="https://github.com/UB-Mannheim/tesseract/wiki">GitHub</a><br>'
                "2. Установите в стандартную папку<br>"
                "3. Укажите путь к tesseract.exe выше"
            )
        )
        help_label.setOpenExternalLinks(True)
        help_label.setWordWrap(True)
        help_label.setStyleSheet(
            "color: #666; font-size: 9pt; padding: 5px; background-color: #f5f5f5; border-radius: 3px;"
        )
        layout.addRow("", help_label)

        group.setLayout(layout)
        self.content_layout.addWidget(group)

    def _create_reset_group(self):
        """Группа кнопок сброса настроек."""
        group = QGroupBox(self.tr("Сброс настроек CVPanel"))
        layout = QVBoxLayout()

        reset_row1 = QHBoxLayout()
        reset_row1.setSpacing(8)
        self.cv_reset_mode_btn = QPushButton(self.tr("🔄 Сброс текущего режима"))
        self.cv_reset_mode_btn.setToolTip(
            self.tr("Сбросить параметры для текущего выбранного алгоритма CV")
        )
        self.cv_reset_all_btn = QPushButton(self.tr("🔄 Сброс всех параметров"))
        self.cv_reset_all_btn.setToolTip(
            self.tr("Сбросить все числовые параметры алгоритмов")
        )
        reset_row1.addWidget(self.cv_reset_mode_btn)
        reset_row1.addWidget(self.cv_reset_all_btn)
        reset_row1.addStretch(1)

        reset_row2 = QHBoxLayout()
        reset_row2.setSpacing(8)
        self.cv_reset_overlay_btn = QPushButton(self.tr("🔄 Сброс overlay"))
        self.cv_reset_overlay_btn.setToolTip(
            self.tr("Сбросить настройки отображения overlay")
        )
        self.cv_reset_factory_btn = QPushButton(self.tr("🔄 К заводским"))
        self.cv_reset_factory_btn.setToolTip(
            self.tr("Полный сброс всех настроек CVPanel")
        )
        reset_row2.addWidget(self.cv_reset_overlay_btn)
        reset_row2.addWidget(self.cv_reset_factory_btn)
        reset_row2.addStretch(1)

        layout.addLayout(reset_row1)
        layout.addLayout(reset_row2)
        group.setLayout(layout)
        self.content_layout.addWidget(group)

    def _create_prompts_editor_group(self):
        """Группа редактора промптов LLM."""
        group = QGroupBox(self.tr("Промпты LLM"))
        layout = QVBoxLayout()

        # Табы с промптами
        self.prompts_tabs = QTabWidget()

        # Tab: Системный промпт
        self.system_prompt_edit = QTextEdit()
        self.system_prompt_edit.setPlaceholderText(
            self.tr("Системный промпт для CV-эксперта...")
        )
        self.system_prompt_edit.setMinimumHeight(200)
        self.prompts_tabs.addTab(self.system_prompt_edit, self.tr("Системный"))

        # Tab: Выбор алгоритма
        self.algo_selector_prompt_edit = QTextEdit()
        self.algo_selector_prompt_edit.setPlaceholderText(
            self.tr("Промпт для выбора алгоритма...")
        )
        self.algo_selector_prompt_edit.setMinimumHeight(200)
        self.prompts_tabs.addTab(
            self.algo_selector_prompt_edit, self.tr("Выбор алгоритма")
        )

        # Tab: Объединённый промпт
        self.combined_prompt_edit = QTextEdit()
        self.combined_prompt_edit.setPlaceholderText(
            self.tr("Объединённый промпт (алгоритм + параметры)...")
        )
        self.combined_prompt_edit.setMinimumHeight(200)
        self.prompts_tabs.addTab(self.combined_prompt_edit, self.tr("Объединённый"))

        # Tab: Контексты алгоритмов
        self.algo_contexts_edit = QTextEdit()
        self.algo_contexts_edit.setPlaceholderText(
            self.tr("JSON контекстов алгоритмов...")
        )
        self.algo_contexts_edit.setMinimumHeight(200)
        self.prompts_tabs.addTab(self.algo_contexts_edit, self.tr("Контексты"))

        layout.addWidget(self.prompts_tabs)

        # Кнопки управления промптами
        buttons_layout = QHBoxLayout()

        self.save_prompts_btn = QPushButton(self.tr("💾 Сохранить промпты"))
        self.save_prompts_btn.setToolTip(self.tr("Сохранить изменения в промптах"))

        self.reset_prompts_btn = QPushButton(self.tr("🔄 Сбросить промпты"))
        self.reset_prompts_btn.setToolTip(
            self.tr("Вернуть промпты к исходным значениям")
        )

        buttons_layout.addWidget(self.save_prompts_btn)
        buttons_layout.addWidget(self.reset_prompts_btn)
        buttons_layout.addStretch()

        layout.addLayout(buttons_layout)

        # Статус изменений
        self.prompts_status_label = QLabel("")
        layout.addWidget(self.prompts_status_label)

        group.setLayout(layout)
        self.content_layout.addWidget(group)

    def _connect_signals(self):
        """Подключение сигналов."""
        # Цвет overlay
        self.cv_default_color_btn.clicked.connect(self._on_pick_overlay_color)

        # Кнопки сброса CVPanel
        self.cv_reset_mode_btn.clicked.connect(self._on_cv_reset_mode)
        self.cv_reset_all_btn.clicked.connect(self._on_cv_reset_all)
        self.cv_reset_overlay_btn.clicked.connect(self._on_cv_reset_overlay)
        self.cv_reset_factory_btn.clicked.connect(self._on_cv_reset_factory)

        # Промпты
        self.save_prompts_btn.clicked.connect(self._on_save_prompts)
        self.reset_prompts_btn.clicked.connect(self._on_reset_prompts)

        # Автосохранение настроек CV
        self.cv_auto_apply_chk.toggled.connect(self._save_cv_settings)
        self.cv_live_preview_default_chk.toggled.connect(self._save_cv_settings)
        self.cv_save_history_chk.toggled.connect(self._save_cv_settings)
        self.cv_save_results_data_chk.toggled.connect(self._save_cv_settings)
        self.cv_confirm_reset_chk.toggled.connect(self._save_cv_settings)
        self.cv_preview_size_spin.valueChanged.connect(self._save_cv_settings)
        self.cv_default_alpha_spin.valueChanged.connect(self._save_cv_settings)
        self.cv_show_metrics_chk.toggled.connect(self._save_cv_settings)
        self.cv_autotune_timeout_spin.valueChanged.connect(self._save_cv_settings)
        self.cv_show_llm_debug_chk.toggled.connect(self._save_cv_settings)
        self.cv_delegate_algo_chk.toggled.connect(self._save_cv_settings)
        self.cv_include_full_context_chk.toggled.connect(self._save_cv_settings)
        self.cv_tuning_mode_combo.currentIndexChanged.connect(
            self._on_cv_tuning_mode_changed
        )
        self.cv_llm_provider_combo.currentIndexChanged.connect(
            self._on_cv_llm_provider_changed
        )
        self.cv_llm_model_combo.currentIndexChanged.connect(
            self._on_cv_llm_model_changed
        )

        # OCR
        self.ocr_tesseract_path_btn.clicked.connect(self._on_pick_tesseract_path)
        self.ocr_check_btn.clicked.connect(self._on_check_tesseract)
        self.ocr_tesseract_path_edit.editingFinished.connect(self._save_cv_settings)
        self.ocr_lang_edit.editingFinished.connect(self._save_cv_settings)
        self.cv_save_ocr_images_chk.toggled.connect(self._save_cv_settings)

    def _load_settings(self):
        """Загрузка настроек."""
        self._load_cv_settings()
        QTimer.singleShot(0, self._connect_linked_llm_settings_tab)
        if self.models_tab and hasattr(self.models_tab, "load_settings"):
            self.models_tab.load_settings()
        if self.omniparser_tab:
            if hasattr(self.omniparser_tab, "load_settings"):
                self.omniparser_tab.load_settings()
            elif hasattr(self.omniparser_tab, "set_config"):
                try:
                    config = (
                        self.settings_manager.get_setting("omniparser", {})
                        if self.settings_manager
                        else {}
                    )
                    if isinstance(config, dict):
                        self.omniparser_tab.set_config(config)
                except Exception:
                    pass
        if self.capture_settings_tab and hasattr(self.capture_settings_tab, "load_settings"):
            self.capture_settings_tab.load_settings()
        self._load_prompts()

    def _load_cv_settings(self):
        """Загрузка настроек CV из settings_manager."""
        if not self.settings_manager:
            self._load_autotune_runtime_settings()
            return

        try:
            # Поведение
            self.cv_auto_apply_chk.setChecked(
                self.settings_manager.get_setting("cv_auto_apply_on_mode_change", True)
            )
            self.cv_live_preview_default_chk.setChecked(
                self.settings_manager.get_setting("cv_live_preview_default", True)
            )
            self.cv_save_history_chk.setChecked(
                self.settings_manager.get_setting("cv_save_params_history", False)
            )
            self.cv_save_results_data_chk.setChecked(
                self.settings_manager.get_setting("cv_save_results_data", True)
            )
            self.cv_confirm_reset_chk.setChecked(
                self.settings_manager.get_setting("cv_confirm_factory_reset", True)
            )

            # Отображение
            self.cv_preview_size_spin.setValue(
                self.settings_manager.get_setting("cv_preview_max_size", 300)
            )
            self.cv_default_alpha_spin.setValue(
                self.settings_manager.get_setting("cv_default_overlay_alpha", 128)
            )
            self.cv_show_metrics_chk.setChecked(
                self.settings_manager.get_setting("cv_show_metrics", True)
            )

            # Цвет overlay
            r = self.settings_manager.get_setting("cv_default_overlay_color_r", 0)
            g = self.settings_manager.get_setting("cv_default_overlay_color_g", 255)
            b = self.settings_manager.get_setting("cv_default_overlay_color_b", 0)
            self._cv_default_overlay_color = (r, g, b)
            self._update_color_button()

            # Auto-Tune
            self._load_autotune_runtime_settings()
            self.cv_show_llm_debug_chk.setChecked(
                self.settings_manager.get_setting("cv_show_llm_debug_panel", False)
            )

            # OCR
            self.ocr_tesseract_path_edit.setText(
                self.settings_manager.get_setting("ocr_tesseract_path", "")
            )
            self.ocr_lang_edit.setText(
                self.settings_manager.get_setting("ocr_language", "eng") or "eng"
            )
            self.cv_save_ocr_images_chk.setChecked(
                self.settings_manager.get_setting("cv_save_ocr_images", False)
            )

        except Exception as e:
            logger.error(f"Error loading CV settings: {e}")

    def _connect_linked_llm_settings_tab(self):
        if self._linked_llm_settings_connected:
            return

        main_window = self.window()
        linked_tab = getattr(main_window, "llm_settings_tab", None)
        if linked_tab is None or not hasattr(linked_tab, "settings_changed"):
            return

        linked_tab.settings_changed.connect(self.refresh_from_external_settings)
        self._linked_llm_settings_connected = True

    def refresh_from_external_settings(self):
        self._load_autotune_runtime_settings()

    def _update_autotune_mode_visibility(self):
        mode_value = str(self.cv_tuning_mode_combo.currentData() or "heuristic")
        llm_enabled = mode_value in {"llm_assisted", "llm_only"}

        for widget in (
            self.cv_llm_provider_label,
            self.cv_llm_provider_combo,
            self.cv_llm_model_label,
            self.cv_llm_model_combo,
            self.cv_llm_model_status_label,
            self.cv_include_full_context_chk,
            self.cv_autotune_timeout_label,
            self.cv_autotune_timeout_spin,
            self.cv_show_llm_debug_chk,
        ):
            widget.setVisible(llm_enabled)


    def _load_autotune_runtime_settings(self):
        self._loading_autotune_settings = True
        try:
            provider = "openai"
            selected_model = ""
            timeout_value = 30
            mode_value = "heuristic"
            delegate_algorithm = False
            include_full_context = True

            if _CONFIG_AVAILABLE:
                config = get_config()
                mode_value = (
                    config.mode.value
                    if hasattr(config.mode, "value")
                    else str(config.mode or "heuristic")
                )
                provider = str(getattr(config.llm, "provider", "openai") or "openai")
                selected_model = str(getattr(config.llm, "model", "") or "")
                timeout_value = int(float(getattr(config.llm, "timeout", 30) or 30))
                delegate_algorithm = bool(
                    getattr(config.llm, "delegate_algorithm_selection", False)
                )
                include_full_context = bool(
                    getattr(config.llm, "include_full_image_context", False)
                )

            if _SECRETS_AVAILABLE:
                provider = str(get_secret("LLM_CV_PROVIDER", provider) or provider)
                selected_model = str(
                    get_secret(
                        f"LLM_CV_MODEL_{str(provider or 'openai').upper()}",
                        selected_model,
                    )
                    or selected_model
                )

            mode_idx = self.cv_tuning_mode_combo.findData(mode_value)
            if mode_idx >= 0:
                self.cv_tuning_mode_combo.setCurrentIndex(mode_idx)

            provider_idx = self.cv_llm_provider_combo.findData(provider)
            if provider_idx >= 0:
                self.cv_llm_provider_combo.setCurrentIndex(provider_idx)

            self.cv_delegate_algo_chk.blockSignals(True)
            self.cv_delegate_algo_chk.setChecked(delegate_algorithm)
            self.cv_delegate_algo_chk.blockSignals(False)
            self.cv_include_full_context_chk.blockSignals(True)
            self.cv_include_full_context_chk.setChecked(include_full_context)
            self.cv_include_full_context_chk.blockSignals(False)

            self._populate_cv_llm_models(provider, selected_model=selected_model)

            self.cv_autotune_timeout_spin.setValue(timeout_value)
            self._update_cv_llm_model_status_label()
            self._update_autotune_mode_visibility()
        finally:
            self._loading_autotune_settings = False

    def _decorate_cv_model_combo_items(self) -> None:
        base_role = Qt.ItemDataRole.UserRole + 10
        for idx in range(self.cv_llm_model_combo.count()):
            base_text = self.cv_llm_model_combo.itemData(idx, base_role)
            if not base_text:
                base_text = self.cv_llm_model_combo.itemText(idx)
                self.cv_llm_model_combo.setItemData(idx, base_text, base_role)
            self.cv_llm_model_combo.setItemText(idx, str(base_text))
            self.cv_llm_model_combo.setItemData(idx, None, Qt.ItemDataRole.ToolTipRole)

    def _populate_cv_llm_models(self, provider: str, selected_model: str = "") -> None:
        provider = str(provider or "").strip().lower() or "openai"
        self.cv_llm_model_combo.blockSignals(True)
        self.cv_llm_model_combo.clear()

        items = []
        if provider == "local":
            items = [
                (model["name"], f"🦙 {model['name']}")
                for model in OLLAMA_VISION_MODELS
                if isinstance(model, dict) and model.get("name")
            ]
        else:
            items = list(GUI_PROVIDER_MODELS.get(provider, []))

        for model_id, model_name in items:
            self.cv_llm_model_combo.addItem(model_name, model_id)

        saved_model = str(selected_model or "").strip()
        if not saved_model and _CONFIG_AVAILABLE:
            saved_model = str(getattr(get_config().llm, "model", "") or "").strip()
        if saved_model:
            idx = self.cv_llm_model_combo.findData(saved_model)
            if idx < 0:
                self.cv_llm_model_combo.insertItem(0, saved_model, saved_model)
                idx = 0
            self.cv_llm_model_combo.setCurrentIndex(idx)
        elif self.cv_llm_model_combo.count():
            self.cv_llm_model_combo.setCurrentIndex(0)

        self._decorate_cv_model_combo_items()
        self.cv_llm_model_combo.blockSignals(False)

    def _update_cv_llm_model_status_label(self) -> None:
        provider = str(self.cv_llm_provider_combo.currentData() or "").strip()
        model = str(self.cv_llm_model_combo.currentData() or "").strip()

        if not provider or not model:
            self.cv_llm_model_status_label.setText(
                self.tr(
                    "Выберите CV-модель для анализа изображений. "
                    "При наличии картинки она будет отправлена в модель напрямую."
                )
            )
            self.cv_llm_model_status_label.setStyleSheet("color: #888;")
            return

        self.cv_llm_model_status_label.setText(
            self.tr(
                "CV: выбранная модель будет использоваться напрямую с изображением. "
                "Если image input не поддерживается, вы увидите ошибку провайдера."
            )
        )
        self.cv_llm_model_status_label.setStyleSheet("color: #2e7d32;")

    def _on_cv_tuning_mode_changed(self, _index=None):
        self._update_autotune_mode_visibility()
        if self._loading_autotune_settings:
            return
        self._save_cv_settings()

    def _on_cv_llm_provider_changed(self, _index=None):
        if self._loading_autotune_settings:
            return
        provider = str(self.cv_llm_provider_combo.currentData() or "openai")
        self._populate_cv_llm_models(provider)
        self._update_cv_llm_model_status_label()
        self._save_cv_settings()

    def _on_cv_llm_model_changed(self, _index=None):
        self._update_cv_llm_model_status_label()
        if self._loading_autotune_settings:
            return
        self._save_cv_settings()

    def _load_prompts(self):
        """Загрузка промптов в редакторы."""
        try:
            from llm.core.prompts.cv_prompts_config import (
                load_custom_prompt,
            )

            self.system_prompt_edit.setPlainText(load_custom_prompt("system"))
            self.algo_selector_prompt_edit.setPlainText(
                load_custom_prompt("algorithm_selector")
            )
            self.combined_prompt_edit.setPlainText(load_custom_prompt("combined"))
            self.algo_contexts_edit.setPlainText(
                load_custom_prompt("algorithm_contexts")
            )

            self._update_prompts_status()

        except Exception as e:
            logger.error(f"Error loading prompts: {e}")
            self.prompts_status_label.setText(self.tr(f"❌ Ошибка загрузки: {e}"))

    def _on_save_prompts(self):
        """Сохранение промптов."""
        try:
            from llm.core.prompts.cv_prompts_config import (
                save_custom_prompt,
            )

            save_custom_prompt("system", self.system_prompt_edit.toPlainText())
            save_custom_prompt(
                "algorithm_selector", self.algo_selector_prompt_edit.toPlainText()
            )
            save_custom_prompt("combined", self.combined_prompt_edit.toPlainText())
            save_custom_prompt(
                "algorithm_contexts", self.algo_contexts_edit.toPlainText()
            )

            self.prompts_status_label.setText(self.tr("✅ Промпты сохранены"))
            self._update_prompts_status()

        except Exception as e:
            logger.error(f"Error saving prompts: {e}")
            QMessageBox.critical(
                self, self.tr("Ошибка"), self.tr(f"Не удалось сохранить промпты: {e}")
            )

    def _on_reset_prompts(self):
        """Сброс промптов к дефолтным."""
        reply = QMessageBox.question(
            self,
            self.tr("Сброс промптов"),
            self.tr("Вернуть все промпты к исходным значениям?"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )

        if reply == QMessageBox.StandardButton.Yes:
            try:
                from llm.core.prompts.cv_prompts_config import (
                    reset_all_prompts,
                )

                defaults = reset_all_prompts()

                self.system_prompt_edit.setPlainText(defaults.get("system", ""))
                self.algo_selector_prompt_edit.setPlainText(
                    defaults.get("algorithm_selector", "")
                )
                self.combined_prompt_edit.setPlainText(defaults.get("combined", ""))
                self.algo_contexts_edit.setPlainText(
                    defaults.get("algorithm_contexts", "")
                )

                self.prompts_status_label.setText(self.tr("✅ Промпты сброшены"))

            except Exception as e:
                logger.error(f"Error resetting prompts: {e}")
                QMessageBox.critical(self, self.tr("Ошибка"), str(e))

    def _update_prompts_status(self):
        """Обновление статуса изменений промптов."""
        try:
            from llm.core.prompts.cv_prompts_config import (
                is_prompt_modified,
            )

            modified = []
            if is_prompt_modified("system"):
                modified.append(self.tr("Системный"))
            if is_prompt_modified("algorithm_selector"):
                modified.append(self.tr("Выбор алгоритма"))
            if is_prompt_modified("combined"):
                modified.append(self.tr("Объединённый"))
            if is_prompt_modified("algorithm_contexts"):
                modified.append(self.tr("Контексты"))

            if modified:
                self.prompts_status_label.setText(
                    self.tr(f"📝 Изменены: {', '.join(modified)}")
                )
            else:
                self.prompts_status_label.setText(self.tr("Промпты не изменены"))

        except Exception:
            pass

    def _on_pick_overlay_color(self):
        """Выбор цвета overlay."""
        r, g, b = self._cv_default_overlay_color
        color = QColorDialog.getColor(
            QColor(r, g, b), self, self.tr("Выбор цвета overlay")
        )
        if color.isValid():
            self._cv_default_overlay_color = (color.red(), color.green(), color.blue())
            self._update_color_button()
            self._update_color_button()
            self._save_cv_settings()

    def _on_pick_tesseract_path(self):
        """Выбор пути к Tesseract."""
        path, _ = QFileDialog.getOpenFileName(
            self,
            self.tr("Выберите исполняемый файл Tesseract"),
            "",
            "Executables (*.exe);;All Files (*.*)",
        )
        if path:
            self.ocr_tesseract_path_edit.setText(path)
            self._save_cv_settings()
            # Автоматически проверяем после выбора
            QTimer.singleShot(100, self._on_check_tesseract)

    def _on_check_tesseract(self):
        """Проверка доступности Tesseract."""
        from vision.text_recognition import TextRecognizer

        tesseract_path = self.ocr_tesseract_path_edit.text().strip()

        try:
            # Создаем распознаватель с указанным путем
            recognizer = TextRecognizer(tesseract_path if tesseract_path else None)

            if recognizer.is_available():
                # Получаем версию
                version = recognizer._get_tesseract_version()
                self.ocr_status_label.setText(
                    self.tr(f"✅ Tesseract {version} доступен")
                )
                self.ocr_status_label.setStyleSheet(
                    "color: green; font-size: 10pt; font-weight: bold;"
                )
            else:
                self.ocr_status_label.setText(self.tr("❌ Tesseract не найден"))
                self.ocr_status_label.setStyleSheet(
                    "color: red; font-size: 10pt; font-weight: bold;"
                )

                # Показываем подсказку
                QMessageBox.warning(
                    self,
                    self.tr("Tesseract не найден"),
                    self.tr(
                        "Tesseract OCR не найден по указанному пути.\n\n"
                        "Убедитесь, что:\n"
                        "1. Tesseract установлен\n"
                        "2. Путь указывает на tesseract.exe\n"
                        "3. Файл существует и доступен"
                    ),
                )
        except Exception as e:
            self.ocr_status_label.setText(self.tr(f"❌ Ошибка: {str(e)[:30]}"))
            self.ocr_status_label.setStyleSheet("color: red; font-size: 10pt;")

    def _save_cv_settings(self, *args):
        """Сохранение настроек CV."""
        try:
            if self.settings_manager:
                # Поведение
                self.settings_manager.set_setting(
                    "cv_auto_apply_on_mode_change", self.cv_auto_apply_chk.isChecked()
                )
                self.settings_manager.set_setting(
                    "cv_live_preview_default",
                    self.cv_live_preview_default_chk.isChecked(),
                )
                self.settings_manager.set_setting(
                    "cv_save_params_history", self.cv_save_history_chk.isChecked()
                )
                self.settings_manager.set_setting(
                    "cv_save_results_data", self.cv_save_results_data_chk.isChecked()
                )
                self.settings_manager.set_setting(
                    "cv_confirm_factory_reset", self.cv_confirm_reset_chk.isChecked()
                )

                # Отображение
                self.settings_manager.set_setting(
                    "cv_preview_max_size", self.cv_preview_size_spin.value()
                )
                self.settings_manager.set_setting(
                    "cv_default_overlay_alpha", self.cv_default_alpha_spin.value()
                )
                self.settings_manager.set_setting(
                    "cv_show_metrics", self.cv_show_metrics_chk.isChecked()
                )

                # Цвет overlay
                r, g, b = self._cv_default_overlay_color
                self.settings_manager.set_setting("cv_default_overlay_color_r", r)
                self.settings_manager.set_setting("cv_default_overlay_color_g", g)
                self.settings_manager.set_setting("cv_default_overlay_color_b", b)

                # Auto-Tune UI
                self.settings_manager.set_setting(
                    "cv_show_llm_debug_panel", self.cv_show_llm_debug_chk.isChecked()
                )

                # OCR
                self.settings_manager.set_setting(
                    "ocr_tesseract_path", self.ocr_tesseract_path_edit.text()
                )
                self.settings_manager.set_setting(
                    "ocr_language", (self.ocr_lang_edit.text() or "eng").strip() or "eng"
                )
                self.settings_manager.set_setting(
                    "cv_save_ocr_images", self.cv_save_ocr_images_chk.isChecked()
                )

                cv_panel = self._get_cv_panel()
                if cv_panel:
                    cv_panel._ocr_settings_changed = True
                    logger.info(
                        "OCR settings changed - TextRecognizer will reload on next use"
                    )

            if not self._loading_autotune_settings and _CONFIG_AVAILABLE:
                config = get_config()
                mode_str = str(self.cv_tuning_mode_combo.currentData() or "heuristic")
                mode_map = {
                    "heuristic": TuningMode.HEURISTIC,
                    "llm_assisted": TuningMode.LLM_ASSISTED,
                    "llm_only": TuningMode.LLM_ONLY,
                }
                config.mode = mode_map.get(mode_str, TuningMode.HEURISTIC)
                config.llm.enabled = mode_str != "heuristic"
                config.llm.provider = str(
                    self.cv_llm_provider_combo.currentData() or "openai"
                )
                config.llm.model = str(self.cv_llm_model_combo.currentData() or "")
                config.llm.timeout = float(self.cv_autotune_timeout_spin.value())
                config.llm.delegate_algorithm_selection = bool(
                    self.cv_delegate_algo_chk.isChecked()
                )
                config.llm.include_full_image_context = bool(
                    self.cv_include_full_context_chk.isChecked()
                )
                set_config(config)

            if _SECRETS_AVAILABLE and not self._loading_autotune_settings:
                provider = str(self.cv_llm_provider_combo.currentData() or "openai")
                model = str(self.cv_llm_model_combo.currentData() or "").strip()
                set_secret("LLM_CV_PROVIDER", provider)
                if model:
                    set_secret(f"LLM_CV_MODEL_{provider.upper()}", model)

            self.settings_changed.emit()

        except Exception as e:
            logger.error(f"Error saving CV settings: {e}")

    def _update_color_button(self):
        """Обновление цвета кнопки overlay."""
        r, g, b = self._cv_default_overlay_color
        self.cv_default_color_btn.setStyleSheet(
            f"background-color: rgb({r}, {g}, {b}); color: {'white' if (r + g + b) / 3 < 128 else 'black'};"
        )

    def _get_cv_panel(self):
        """Получить CVPanel из главного окна."""
        try:
            main_window = self.window()
            if hasattr(main_window, "selector") and main_window.selector:
                if hasattr(main_window.selector, "cv_panel"):
                    return main_window.selector.cv_panel
        except Exception as e:
            logger.debug(f"Could not get CV panel: {e}")
        return None

    def _on_cv_reset_mode(self):
        """Сброс параметров текущего режима."""
        panel = self._get_cv_panel()
        if panel and hasattr(panel, "reset_current_mode_params"):
            panel.reset_current_mode_params()
            QMessageBox.information(
                self, self.tr("Сброс"), self.tr("Параметры режима сброшены")
            )
        else:
            QMessageBox.warning(self, self.tr("Ошибка"), self.tr("CVPanel не найдена"))

    def _on_cv_reset_all(self):
        """Сброс всех параметров."""
        panel = self._get_cv_panel()
        if panel and hasattr(panel, "reset_all_params"):
            panel.reset_all_params()
            QMessageBox.information(
                self, self.tr("Сброс"), self.tr("Все параметры сброшены")
            )
        else:
            QMessageBox.warning(self, self.tr("Ошибка"), self.tr("CVPanel не найдена"))

    def _on_cv_reset_overlay(self):
        """Сброс настроек overlay."""
        panel = self._get_cv_panel()
        if panel and hasattr(panel, "reset_overlay_settings"):
            panel.reset_overlay_settings()
            QMessageBox.information(self, self.tr("Сброс"), self.tr("Overlay сброшен"))
        else:
            QMessageBox.warning(self, self.tr("Ошибка"), self.tr("CVPanel не найдена"))

    def _on_cv_reset_factory(self):
        """Полный сброс к заводским."""
        if self.cv_confirm_reset_chk.isChecked():
            reply = QMessageBox.question(
                self,
                self.tr("Заводской сброс"),
                self.tr("Сбросить ВСЕ настройки CVPanel к заводским?"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return

        panel = self._get_cv_panel()
        if panel and hasattr(panel, "reset_to_factory"):
            panel.reset_to_factory()
            QMessageBox.information(
                self, self.tr("Сброс"), self.tr("Настройки сброшены к заводским")
            )
        else:
            QMessageBox.warning(self, self.tr("Ошибка"), self.tr("CVPanel не найдена"))

    def retranslate_ui(self):
        """Обновление переводов."""
        settings_idx = self.main_tabs.indexOf(self.settings_tab)
        if settings_idx >= 0:
            self.main_tabs.setTabText(settings_idx, self.tr("Настройки CV"))
        if self.models_tab:
            models_idx = self.main_tabs.indexOf(self.models_tab)
            if models_idx >= 0:
                self.main_tabs.setTabText(
                    models_idx, self.models_tab.tr("Управление моделями")
                )
            if hasattr(self.models_tab, "retranslate_ui"):
                self.models_tab.retranslate_ui()
        if self.omniparser_tab:
            omni_idx = self.main_tabs.indexOf(self.omniparser_tab)
            if omni_idx >= 0:
                self.main_tabs.setTabText(
                    omni_idx, self.omniparser_tab.tr("Модели OmniParser")
                )
            if hasattr(self.omniparser_tab, "retranslate_ui"):
                self.omniparser_tab.retranslate_ui()

        # Поведение
        self.cv_auto_apply_chk.setText(self.tr("Авто-применение при смене режима"))
        self.cv_live_preview_default_chk.setText(self.tr("Live Preview по умолчанию"))
        self.cv_save_history_chk.setText(self.tr("Сохранять историю параметров"))
        self.cv_save_results_data_chk.setText(self.tr("Сохранять данные результатов"))
        self.cv_confirm_reset_chk.setText(self.tr("Подтверждение при заводском сбросе"))

        # Отображение
        self.cv_preview_size_label.setText(self.tr("Размер превью (px):"))
        self.cv_default_color_label.setText(self.tr("Цвет overlay:"))
        self.cv_default_color_btn.setText(self.tr("🎨 Выбрать"))
        self.cv_default_alpha_label.setText(self.tr("Прозрачность:"))
        self.cv_show_metrics_chk.setText(self.tr("Показывать метрики"))

        # Auto-Tune
        self.cv_autotune_sync_label.setText(
            self.tr(
                "Эти CV-настройки синхронизированы с вкладкой 'Настройки LLM'. "
                "Здесь отдельно настраиваются AI выбор метода и автоподбор параметров."
            )
        )
        self.cv_method_selection_title_label.setText(
            self.tr("Сценарий 1: автовыбор метода")
        )
        self.cv_delegate_algo_chk.setText(
            self.tr("AI выбирать метод перед подбором параметров")
        )
        self.cv_delegate_algo_chk.setToolTip(
            self.tr(
                "Включает сценарий, где система сначала выбирает подходящий CV-метод, "
                "а затем подбирает параметры для него."
            )
        )
        self.cv_params_tuning_title_label.setText(
            self.tr("Сценарий 2: автоподбор параметров")
        )
        self.cv_tuning_mode_label.setText(self.tr("Режим подбора параметров:"))
        self.cv_llm_provider_label.setText(self.tr("Провайдер CV модели:"))
        self.cv_llm_model_label.setText(self.tr("Модель для CV:"))
        self.cv_autotune_timeout_label.setText(self.tr("Таймаут auto-tune (сек):"))
        self.cv_show_llm_debug_chk.setText(self.tr("Показывать LLM debug панель"))

        # OCR
        self.ocr_tesseract_path_label.setText(self.tr("Путь к Tesseract:"))
        self.ocr_lang_label.setText(self.tr("Языки (через +):"))
        self.cv_save_ocr_images_chk.setText(self.tr("Сохранять изображения OCR"))

        # Сброс
        self.cv_reset_mode_btn.setText(self.tr("🔄 Сброс текущего режима"))
        self.cv_reset_all_btn.setText(self.tr("🔄 Сброс всех параметров"))
        self.cv_reset_overlay_btn.setText(self.tr("🔄 Сброс overlay"))
        self.cv_reset_factory_btn.setText(self.tr("🔄 К заводским"))

        # Промпты
        self.prompts_tabs.setTabText(0, self.tr("Системный"))
        self.prompts_tabs.setTabText(1, self.tr("Выбор алгоритма"))
        self.prompts_tabs.setTabText(2, self.tr("Объединённый"))
        self.prompts_tabs.setTabText(3, self.tr("Контексты"))
        self.save_prompts_btn.setText(self.tr("💾 Сохранить промпты"))
        self.reset_prompts_btn.setText(self.tr("🔄 Сбросить промпты"))
        self._update_cv_llm_model_status_label()
