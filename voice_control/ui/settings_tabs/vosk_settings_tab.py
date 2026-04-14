"""
Вкладка настроек для Vosk.
"""

import logging
import os
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLineEdit,
    QGroupBox,
    QFormLayout,
    QComboBox,
    QPushButton,
    QFileDialog,
    QMessageBox,
    QProgressBar,
    QSizePolicy,
    QDialog,
    QLabel,
    QScrollArea,
)
from PySide6.QtCore import Signal, QStandardPaths, QThread, Slot, Qt, QEvent, QTimer
import requests
import zipfile
import shutil
import json  # Для парсинга списка моделей, если он будет в JSON
import subprocess
from typing import TYPE_CHECKING

# Импортируем новые модули
from utils.app_paths import get_runtime_file
from voice_control.utils.vosk_paths import get_vosk_models_dir
from voice_control.utils.vosk_model_loader import VoskModelTester, ModelLoadingDialog
from voice_control.utils.vosk_config import resolve_vosk_settings
from .recording_limit import (
    add_recording_limit_row,
    load_recording_limit,
    retranslate_recording_limit_row,
    save_recording_limit,
)
from .vosk_model_downloader import VoskModelDownloader, VoskModelRegistry

if TYPE_CHECKING:
    from settings_modules.settings_manager import SettingsManager

# from voice_control.recognizers.base_recognizer import BaseRecognizer # Если нужно

logger = logging.getLogger(__name__)


class VoskModelsLoaderThread(QThread):
    models_loaded = Signal(list)
    error = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)

    def run(self):
        try:
            models = VoskModelRegistry.get_available_models()
            self.models_loaded.emit(models)
        except Exception as e:
            logger.error(f"Ошибка фоновой загрузки списка моделей Vosk: {e}")
            self.error.emit(str(e))


class LazyComboBox(QComboBox):
    popupRequested = Signal()

    def showPopup(self):
        self.popupRequested.emit()
        super().showPopup()


class VoskSettingsTab(QWidget):

    def __init__(self, parent=None):
        super().__init__(parent)
        self.available_models = []
        self._stt_models = []  # Фильтрованный список STT моделей
        self._models_loader_thread = None
        self._models_loaded = False
        self._models_loading = False
        self._init_ui()
        self._populate_vosk_options()
        self._refresh_installed_models()  # Загружаем список установленных моделей

        # Таймер обновления RAM
        self._ram_timer = QTimer(self)
        self._ram_timer.timeout.connect(self._update_ram_usage)
        self._ram_timer.start(2000)  # Обновляем каждые 2 секунды
        self._update_ram_usage()  # Первый вызов сразу

    def retranslate_ui(self):
        self.vosk_settings_group.setTitle(self.tr("Настройки Vosk"))
        self.vosk_model_path_edit.setPlaceholderText(
            self.tr("Укажите путь к модели Vosk")
        )
        self.vosk_browse_model_button.setText("📁")
        self.vosk_model_path_edit.setToolTip(
            self.tr("Укажите путь к папке модели Vosk")
        )
        self.vosk_browse_model_button.setToolTip(
            self.tr("Выбрать папку с моделью Vosk")
        )

        # Обновляем тексты меток формы напрямую
        if hasattr(self, "label_model_path"):
            self.label_model_path.setText(self.tr("Путь к модели:"))
        if hasattr(self, "label_lang_filter"):
            self.label_lang_filter.setText(self.tr("Язык модели:"))
        if hasattr(self, "label_model_selection"):
            self.label_model_selection.setText(self.tr("Выберите модель:"))
        if hasattr(self, "label_progress"):
            self.label_progress.setText(self.tr("Прогресс:"))
        if hasattr(self, "label_mode"):
            self.label_mode.setText(self.tr("Режим работы:"))
        if hasattr(self, "label_sample_rate"):
            self.label_sample_rate.setText(self.tr("Частота дискретизации (Гц):"))
        retranslate_recording_limit_row(self)

        self.vosk_model_selection_combo.setToolTip(
            self.tr("Выберите модель из списка доступных для скачивания.")
        )
        self.vosk_download_model_button.setText("📥 " + self.tr("Скачать выбранную"))
        self.vosk_download_model_button.setToolTip(
            self.tr("Скачать и распаковать выбранную модель")
        )
        self.vosk_sample_rate_combo.setToolTip(
            self.tr(
                "Убедитесь, что выбранная частота дискретизации соответствует модели Vosk."
            )
        )
        self.vosk_test_model_button.setText("✅ " + self.tr("Проверить модель"))
        self.vosk_test_model_button.setToolTip(
            self.tr("Проверить корректность модели и возможность её загрузки.")
        )
        self.open_models_folder_button.setText("📂 " + self.tr("Открыть папку моделей"))
        self.open_models_folder_button.setToolTip(
            self.tr("Открыть папку со скачанными моделями в проводнике")
        )
        self.vosk_download_progress_bar.setToolTip(
            self.tr("Ход скачивания выбранной модели")
        )
        if hasattr(self, "label_download"):
            self.label_download.setText("")

        # Группа скачивания модели
        if hasattr(self, "vosk_download_group"):
            self.vosk_download_group.setTitle(self.tr("Скачивание модели"))

        # Быстрые действия (теперь в группе скачивания)
        self.quick_ru_button.setText("📥 " + self.tr("Русская (small)"))
        self.quick_en_button.setText("📥 " + self.tr("Английская (small)"))
        self.quick_help_button.setText("❓ " + self.tr("Справка"))
        self.quick_ru_button.setToolTip(
            self.tr("Скачать vosk-model-small-ru-0.22 (45 MB)")
        )
        self.quick_en_button.setToolTip(
            self.tr("Скачать vosk-model-small-en-us-0.15 (40 MB)")
        )
        self.quick_help_button.setToolTip(self.tr("Открыть справку по моделям Vosk"))

        # Группа установленных моделей
        if hasattr(self, "vosk_installed_group"):
            self.vosk_installed_group.setTitle(self.tr("Установленные модели"))
        if hasattr(self, "use_model_button"):
            self.use_model_button.setText("✅ " + self.tr("Использовать"))
            self.use_model_button.setToolTip(
                self.tr("Установить выбранную модель как текущую")
            )
        if hasattr(self, "delete_model_button"):
            self.delete_model_button.setText("🗑️ " + self.tr("Удалить"))
            self.delete_model_button.setToolTip(self.tr("Удалить выбранную модель"))
        if hasattr(self, "refresh_models_button"):
            self.refresh_models_button.setText("🔄 " + self.tr("Обновить"))
            self.refresh_models_button.setToolTip(
                self.tr("Обновить список установленных моделей")
            )

        # Группа пунктуации
        if hasattr(self, "vosk_punctuation_group"):
            self.vosk_punctuation_group.setTitle(
                self.tr("Восстановление пунктуации (опционально)")
            )
        if hasattr(self, "punctuation_enabled_checkbox"):
            self.punctuation_enabled_checkbox.setText(
                self.tr("Включить восстановление пунктуации и регистра")
            )

        # Обновляем тексты режима
        self.vosk_mode_combo.setItemText(0, self.tr("Пакетный (Batch)"))
        self.vosk_mode_combo.setItemText(1, self.tr("Потоковый (Streaming)"))
        self.vosk_mode_combo.setToolTip(
            self.tr(
                "Выберите режим работы распознавания.\nПотоковый режим позволяет получать результаты в реальном времени."
            )
        )

        if self.vosk_model_selection_combo.count() > 0:
            self.vosk_model_selection_combo.setItemText(
                0, self.tr("Выберите модель...")
            )

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    def _init_ui(self):
        # Используем self.layout если установлен
        if not self.layout():
            layout = QVBoxLayout(self)
            layout.setContentsMargins(0, 0, 0, 0)
        else:
            layout = self.layout()
            layout.setContentsMargins(0, 0, 0, 0)

        # Scroll area
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        # Убираем рамку у скролла
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setSpacing(10)
        content_layout.setContentsMargins(12, 12, 12, 12)

        # ===== ГРУППА 1: Настройки текущей модели =====
        self.vosk_settings_group = QGroupBox()
        vosk_form_layout = QFormLayout(self.vosk_settings_group)
        vosk_form_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)

        self.vosk_model_path_edit = QLineEdit()
        self.vosk_model_path_edit.textChanged.connect(self._update_model_status)
        self.vosk_browse_model_button = QPushButton("📁")
        self.vosk_browse_model_button.clicked.connect(self._browse_vosk_model)
        # Индикатор статуса модели
        self.model_status_label = QLabel()
        # Строка пути к модели: поле + кнопка + статус
        model_path_layout = QHBoxLayout()
        model_path_layout.addWidget(self.vosk_model_path_edit)
        self.vosk_browse_model_button.setSizePolicy(
            QSizePolicy.Fixed, QSizePolicy.Fixed
        )
        model_path_layout.addWidget(self.vosk_browse_model_button)
        model_path_layout.addWidget(self.model_status_label)
        self.label_model_path = QLabel(self.tr("Путь к модели:"))
        vosk_form_layout.addRow(self.label_model_path, model_path_layout)

        self.vosk_sample_rate_combo = QComboBox()
        self.label_sample_rate = QLabel(self.tr("Частота дискретизации (Гц):"))
        vosk_form_layout.addRow(self.label_sample_rate, self.vosk_sample_rate_combo)

        # Режим работы: batch или streaming
        self.vosk_mode_combo = QComboBox()
        self.label_mode = QLabel(self.tr("Режим работы:"))
        vosk_form_layout.addRow(self.label_mode, self.vosk_mode_combo)
        add_recording_limit_row(self, vosk_form_layout)

        # Кнопки проверки и открытия папки
        self.vosk_test_model_button = QPushButton("✅ " + self.tr("Проверить модель"))
        self.vosk_test_model_button.clicked.connect(self._test_model_loading)
        self.open_models_folder_button = QPushButton(
            "📂 " + self.tr("Открыть папку моделей")
        )
        self.open_models_folder_button.clicked.connect(self._open_models_folder)
        test_row = QHBoxLayout()
        self.vosk_test_model_button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.open_models_folder_button.setSizePolicy(
            QSizePolicy.Fixed, QSizePolicy.Fixed
        )
        test_row.addWidget(self.vosk_test_model_button)
        test_row.addWidget(self.open_models_folder_button)
        test_row.addStretch()
        self.label_test = QLabel("")
        vosk_form_layout.addRow(self.label_test, test_row)

        # Отображение использования RAM моделями
        self.ram_usage_label = QLabel(self.tr("🧠 RAM: вычисление..."))
        self.ram_usage_label.setStyleSheet("color: #666; font-size: 11px;")
        self.ram_usage_label.setToolTip(
            self.tr(
                "Память, занимаемая загруженными моделями (обновляется каждые 2 сек)"
            )
        )
        vosk_form_layout.addRow(self.tr("Использование памяти:"), self.ram_usage_label)

        # Поле языка убрано - язык определяется моделью автоматически
        self.vosk_language_combo = QComboBox()  # Скрытый, для совместимости
        self.vosk_language_combo.setVisible(False)

        content_layout.addWidget(self.vosk_settings_group)

        # ===== ГРУППА 2: Скачивание модели + Быстрые действия =====
        self.vosk_download_group = QGroupBox(self.tr("Скачивание модели"))
        download_main_layout = QVBoxLayout(self.vosk_download_group)

        # Быстрые действия в начале группы скачивания
        quick_layout = QHBoxLayout()
        self.quick_ru_button = QPushButton("📥 " + self.tr("Русская (small)"))
        self.quick_en_button = QPushButton("📥 " + self.tr("Английская (small)"))
        self.quick_help_button = QPushButton("❓ " + self.tr("Справка"))
        self.quick_ru_button.setToolTip(
            self.tr("Скачать vosk-model-small-ru-0.22 (45 MB)")
        )
        self.quick_en_button.setToolTip(
            self.tr("Скачать vosk-model-small-en-us-0.15 (40 MB)")
        )
        self.quick_help_button.setToolTip(self.tr("Открыть справку по моделям Vosk"))
        for btn in (self.quick_ru_button, self.quick_en_button, self.quick_help_button):
            btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.quick_ru_button.clicked.connect(self._quick_download_ru_model)
        self.quick_en_button.clicked.connect(self._quick_download_en_model)
        self.quick_help_button.clicked.connect(self._open_quick_help)
        quick_layout.addWidget(self.quick_ru_button)
        quick_layout.addWidget(self.quick_en_button)
        quick_layout.addWidget(self.quick_help_button)
        quick_layout.addStretch()
        download_main_layout.addLayout(quick_layout)

        # Разделитель
        from PySide6.QtWidgets import QFrame

        separator = QFrame()
        separator.setFrameShape(QFrame.Shape.HLine)
        separator.setFrameShadow(QFrame.Shadow.Sunken)
        separator.setStyleSheet("margin: 8px 0;")
        download_main_layout.addWidget(separator)

        # Расширенный выбор модели
        download_form_layout = QFormLayout()
        download_form_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)

        self.vosk_lang_filter_combo = LazyComboBox()
        self.label_lang_filter = QLabel(self.tr("Язык модели:"))
        download_form_layout.addRow(self.label_lang_filter, self.vosk_lang_filter_combo)
        self.vosk_lang_filter_combo.currentIndexChanged.connect(
            self._on_lang_filter_changed
        )
        self.vosk_lang_filter_combo.popupRequested.connect(self._ensure_models_loaded)

        self.vosk_model_selection_combo = LazyComboBox()
        self.label_model_selection = QLabel(self.tr("Выберите модель:"))
        download_form_layout.addRow(
            self.label_model_selection, self.vosk_model_selection_combo
        )
        # Путь к модели обновляется только после скачивания, не при выборе в списке
        self.vosk_model_selection_combo.popupRequested.connect(
            self._ensure_models_loaded
        )

        self.vosk_download_model_button = QPushButton(
            "📥 " + self.tr("Скачать выбранную")
        )
        self.vosk_download_model_button.clicked.connect(
            self._download_selected_vosk_model
        )
        download_row = QHBoxLayout()
        self.vosk_download_model_button.setSizePolicy(
            QSizePolicy.Fixed, QSizePolicy.Fixed
        )
        download_row.addWidget(self.vosk_download_model_button)
        download_row.addStretch()
        self.label_download = QLabel("")
        download_form_layout.addRow(self.label_download, download_row)

        self.vosk_download_progress_bar = QProgressBar()
        self.vosk_download_progress_bar.setVisible(False)
        self.label_progress = QLabel(self.tr("Прогресс:"))
        self.label_progress.setVisible(False)
        download_form_layout.addRow(
            self.label_progress, self.vosk_download_progress_bar
        )

        download_main_layout.addLayout(download_form_layout)
        content_layout.addWidget(self.vosk_download_group)

        # ===== ГРУППА 3: Установленные модели =====
        self.vosk_installed_group = QGroupBox(self.tr("Установленные модели"))
        installed_layout = QVBoxLayout(self.vosk_installed_group)

        from PySide6.QtWidgets import QListWidget, QListWidgetItem

        self.installed_models_list = QListWidget()
        self.installed_models_list.setMaximumHeight(120)
        self.installed_models_list.itemDoubleClicked.connect(
            self._on_installed_model_double_clicked
        )
        installed_layout.addWidget(self.installed_models_list)

        installed_buttons = QHBoxLayout()
        self.use_model_button = QPushButton("✅ " + self.tr("Использовать"))
        self.use_model_button.clicked.connect(self._use_selected_installed_model)
        self.delete_model_button = QPushButton("🗑️ " + self.tr("Удалить"))
        self.delete_model_button.clicked.connect(self._delete_selected_installed_model)
        self.refresh_models_button = QPushButton("🔄 " + self.tr("Обновить"))
        self.refresh_models_button.clicked.connect(self._refresh_installed_models)
        for btn in (
            self.use_model_button,
            self.delete_model_button,
            self.refresh_models_button,
        ):
            btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        installed_buttons.addWidget(self.use_model_button)
        installed_buttons.addWidget(self.delete_model_button)
        installed_buttons.addWidget(self.refresh_models_button)
        installed_buttons.addStretch()
        installed_layout.addLayout(installed_buttons)

        content_layout.addWidget(self.vosk_installed_group)

        # ===== ГРУППА 4: Восстановление пунктуации (опционально) =====
        self.vosk_punctuation_group = QGroupBox(
            self.tr("Восстановление пунктуации (опционально)")
        )
        punctuation_layout = QVBoxLayout(self.vosk_punctuation_group)

        # Checkbox для включения/отключения
        from PySide6.QtWidgets import QCheckBox

        self.punctuation_enabled_checkbox = QCheckBox(
            self.tr("Включить восстановление пунктуации и регистра")
        )
        self.punctuation_enabled_checkbox.setToolTip(
            self.tr(
                "Добавляет знаки препинания и заглавные буквы к распознанному тексту.\n"
                "Модель загружается автоматически из HuggingFace Hub при первом использовании."
            )
        )
        self.punctuation_enabled_checkbox.stateChanged.connect(
            self._on_punctuation_enabled_changed
        )
        punctuation_layout.addWidget(self.punctuation_enabled_checkbox)

        # Форма настроек пунктуации
        punctuation_form = QFormLayout()
        punctuation_form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)

        # Путь к модели пунктуации
        self.punctuation_model_path_edit = QLineEdit()
        self.punctuation_model_path_edit.setPlaceholderText(
            self.tr("Опционально: путь к локальной модели")
        )
        self.punctuation_model_path_edit.textChanged.connect(
            self._update_punctuation_model_status
        )
        self.punctuation_browse_button = QPushButton("📁")
        self.punctuation_browse_button.clicked.connect(self._browse_punctuation_model)
        self.punctuation_browse_button.setSizePolicy(
            QSizePolicy.Fixed, QSizePolicy.Fixed
        )
        self.punctuation_status_label = QLabel()

        punctuation_path_layout = QHBoxLayout()
        punctuation_path_layout.addWidget(self.punctuation_model_path_edit)
        punctuation_path_layout.addWidget(self.punctuation_browse_button)
        punctuation_path_layout.addWidget(self.punctuation_status_label)

        self.label_punctuation_path = QLabel(self.tr("Локальная модель:"))
        punctuation_form.addRow(self.label_punctuation_path, punctuation_path_layout)
        punctuation_layout.addLayout(punctuation_form)

        # Список установленных моделей пунктуации
        self.installed_punctuation_list = QListWidget()
        self.installed_punctuation_list.setMaximumHeight(80)
        self.installed_punctuation_list.itemDoubleClicked.connect(
            self._use_selected_punctuation_model
        )
        punctuation_layout.addWidget(self.installed_punctuation_list)

        # Кнопки управления моделями пунктуации
        punctuation_buttons = QHBoxLayout()
        self.use_punctuation_button = QPushButton("✅ " + self.tr("Использовать"))
        self.use_punctuation_button.clicked.connect(
            self._use_selected_punctuation_model
        )
        self.download_punctuation_ru_button = QPushButton("📥 RU")
        self.download_punctuation_ru_button.setToolTip(
            self.tr("Скачать модель пунктуации для русского (~600 MB)")
        )
        self.download_punctuation_ru_button.clicked.connect(
            lambda: self._download_punctuation_model("ru")
        )
        self.download_punctuation_en_button = QPushButton("📥 EN")
        self.download_punctuation_en_button.setToolTip(
            self.tr("Скачать модель пунктуации для английского (~500 MB)")
        )
        self.download_punctuation_en_button.clicked.connect(
            lambda: self._download_punctuation_model("en")
        )
        self.download_punctuation_de_button = QPushButton("📥 DE")
        self.download_punctuation_de_button.setToolTip(
            self.tr("Скачать модель пунктуации для немецкого (~500 MB)")
        )
        self.download_punctuation_de_button.clicked.connect(
            lambda: self._download_punctuation_model("de")
        )
        self.refresh_punctuation_button = QPushButton("🔄")
        self.refresh_punctuation_button.setToolTip(
            self.tr("Обновить список моделей пунктуации")
        )
        self.refresh_punctuation_button.clicked.connect(
            self._refresh_punctuation_models
        )

        # Метка с информацией о размере
        punctuation_size_label = QLabel(self.tr("(~1.5 GB на все модели)"))
        punctuation_size_label.setStyleSheet("color: gray; font-size: 11px;")

        for btn in (
            self.use_punctuation_button,
            self.download_punctuation_ru_button,
            self.download_punctuation_en_button,
            self.download_punctuation_de_button,
            self.refresh_punctuation_button,
        ):
            btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

        punctuation_buttons.addWidget(self.use_punctuation_button)
        punctuation_buttons.addWidget(self.download_punctuation_ru_button)
        punctuation_buttons.addWidget(self.download_punctuation_en_button)
        punctuation_buttons.addWidget(self.download_punctuation_de_button)
        punctuation_buttons.addWidget(self.refresh_punctuation_button)
        punctuation_buttons.addWidget(punctuation_size_label)
        punctuation_buttons.addStretch()
        punctuation_layout.addLayout(punctuation_buttons)

        # Прогресс-бар для скачивания
        self.punctuation_progress_bar = QProgressBar()
        self.punctuation_progress_bar.setVisible(False)
        punctuation_layout.addWidget(self.punctuation_progress_bar)

        # Справка по установке зависимостей
        help_text = QLabel(
            self.tr(
                "<b>Требуемые зависимости:</b><br>"
                "<code>pip install transformers torch --index-url https://download.pytorch.org/whl/cpu</code><br>"
                "<span style='color: gray; font-size: 10px;'>Размер: ~1.2 GB. Для работы также требуется ~1.5 GB RAM.</span>"
            )
        )
        help_text.setTextFormat(Qt.RichText)
        help_text.setWordWrap(True)
        help_text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        help_text.setStyleSheet(
            "background-color: rgba(100, 100, 100, 30); padding: 8px; border-radius: 4px;"
        )
        punctuation_layout.addWidget(help_text)

        # Скрытая группа для совместимости
        self.vosk_quick_actions_group = QGroupBox()
        self.vosk_quick_actions_group.setVisible(False)

        content_layout.addWidget(self.vosk_punctuation_group)

        # Обновляем список моделей пунктуации
        self._refresh_punctuation_models()
        self._update_punctuation_ui_state()

        content_layout.addStretch()

        # Завершаем scroll area
        scroll.setWidget(content)
        layout.addWidget(scroll)

        # Убираем устаревшие заголовки
        # self.vosk_quick_actions_group.setTitle(self.tr("Быстрые действия"))
        self.quick_ru_button.setText("📥 " + self.tr("Скачать small RU"))
        self.quick_en_button.setText("📥 " + self.tr("Скачать small EN"))
        self.quick_help_button.setText("❓ " + self.tr("Быстрая справка"))

        self._apply_layout_standards()
        self._init_models_placeholder()

    def _apply_layout_standards(self):
        """Применяет стандарты размеров к элементам интерфейса."""
        # Константы размеров
        BUTTON_MIN_WIDTH = 130
        COMBO_MIN_WIDTH = 200
        LINEEDIT_MIN_WIDTH = 300

        if isinstance(self.layout(), QVBoxLayout):
            self.layout().setContentsMargins(12, 12, 12, 12)
            self.layout().setSpacing(8)
        form = self.vosk_settings_group.layout()
        if form:
            form.setContentsMargins(8, 8, 8, 8)
            form.setSpacing(8)
        quick = self.vosk_quick_actions_group.layout()
        if quick:
            quick.setContentsMargins(8, 8, 8, 8)
            quick.setSpacing(8)

        # Поля ввода
        self.vosk_model_path_edit.setSizePolicy(
            QSizePolicy.Expanding, QSizePolicy.Fixed
        )
        self.vosk_model_path_edit.setMinimumWidth(LINEEDIT_MIN_WIDTH)
        self.vosk_model_path_edit.setMinimumHeight(28)

        if hasattr(self, "punctuation_model_path_edit"):
            self.punctuation_model_path_edit.setSizePolicy(
                QSizePolicy.Expanding, QSizePolicy.Fixed
            )
            self.punctuation_model_path_edit.setMinimumWidth(LINEEDIT_MIN_WIDTH)
            self.punctuation_model_path_edit.setMinimumHeight(28)

        # Комбобоксы - минимальная ширина
        combos = [
            self.vosk_model_selection_combo,
            self.vosk_sample_rate_combo,
            self.vosk_mode_combo,
        ]
        if hasattr(self, "vosk_lang_filter_combo"):
            combos.append(self.vosk_lang_filter_combo)

        for c in combos:
            c.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            c.setMinimumWidth(COMBO_MIN_WIDTH)
            c.setMinimumHeight(28)

        # Кнопки с текстом - минимальная ширина
        buttons_with_text = [
            self.vosk_download_model_button,
            self.vosk_test_model_button,
            self.open_models_folder_button,
            self.quick_ru_button,
            self.quick_en_button,
            self.quick_help_button,
        ]
        if hasattr(self, "use_model_button"):
            buttons_with_text.extend(
                [
                    self.use_model_button,
                    self.delete_model_button,
                    self.refresh_models_button,
                ]
            )
        if hasattr(self, "use_punctuation_button"):
            buttons_with_text.append(self.use_punctuation_button)

        for btn in buttons_with_text:
            btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            btn.setMinimumWidth(BUTTON_MIN_WIDTH)
            btn.setMinimumHeight(28)

        # Маленькие кнопки (иконки)
        small_buttons = [self.vosk_browse_model_button]
        if hasattr(self, "punctuation_browse_button"):
            small_buttons.append(self.punctuation_browse_button)
        if hasattr(self, "refresh_punctuation_button"):
            small_buttons.append(self.refresh_punctuation_button)

        for btn in small_buttons:
            btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            btn.setFixedWidth(40)
            btn.setMinimumHeight(28)

    def _get_cache_path(self):
        return os.fspath(get_runtime_file("voice_control", "vosk_models_cache.json"))

    def _apply_models_to_combo(self, models):
        self.available_models = models or []

        # Фильтруем: только STT модели (исключаем obsolete, spk, tts, recasepunc)
        NON_STT_TYPES = {"spk", "tts"}
        self._stt_models = []
        for m in self.available_models:
            # Пропускаем устаревшие
            if str(m.get("obsolete", "false")).lower() == "true":
                continue
            # Пропускаем не-STT типы
            model_type = m.get("type", "").lower()
            if model_type in NON_STT_TYPES:
                continue
            # Пропускаем модели пунктуации
            name = m.get("name", "").lower()
            if "recasepunc" in name:
                continue
            self._stt_models.append(m)

        # Заполняем список языков
        self._populate_lang_filter()

        # Обновляем список моделей
        self._update_models_for_lang()

    def _populate_lang_filter(self):
        """Заполняет выпадающий список языков."""
        self.vosk_lang_filter_combo.blockSignals(True)
        self.vosk_lang_filter_combo.clear()
        self.vosk_lang_filter_combo.addItem(self.tr("Все языки"), "all")

        # Собираем уникальные языки
        langs = {}
        for m in self._stt_models:
            lang = m.get("lang", "")
            lang_text = m.get("lang_text", lang.upper())
            if lang and lang not in langs:
                langs[lang] = lang_text

        # Сортируем по алфавиту
        for lang, lang_text in sorted(langs.items(), key=lambda x: x[1]):
            self.vosk_lang_filter_combo.addItem(f"{lang_text} ({lang})", lang)

        self.vosk_lang_filter_combo.blockSignals(False)

    def _on_lang_filter_changed(self, index):
        """Обработчик изменения фильтра языка."""
        self._update_models_for_lang()
        # Автовыбор первой модели (обычно small)
        if self.vosk_model_selection_combo.count() > 1:
            self.vosk_model_selection_combo.setCurrentIndex(1)

    def _update_models_for_lang(self):
        """Обновляет список моделей для выбранного языка."""
        selected_lang = self.vosk_lang_filter_combo.currentData()

        self.vosk_model_selection_combo.blockSignals(True)
        self.vosk_model_selection_combo.clear()
        self.vosk_model_selection_combo.addItem(self.tr("Выберите модель..."), None)

        # Фильтруем по языку
        if selected_lang == "all":
            filtered = self._stt_models
        else:
            filtered = [
                m for m in self._stt_models if m.get("lang", "") == selected_lang
            ]

        # Сортируем: small первыми, потом по имени
        sorted_models = sorted(
            filtered,
            key=lambda x: (not "small" in x.get("name", "").lower(), x.get("name", "")),
        )

        for model_info in sorted_models:
            name = model_info.get("name") or ""
            size_mb = model_info.get("size_mb", 0)

            # Формат размера: просто MB
            if size_mb >= 1000:
                size_text = f"{size_mb / 1000:.1f} GB"
            else:
                size_text = f"{int(size_mb)} MB"

            display_text = f"{name} ({size_text})"
            self.vosk_model_selection_combo.addItem(display_text, model_info)
        self.vosk_model_selection_combo.blockSignals(False)

    def _load_cached_models(self):
        cache_path = self._get_cache_path()
        models = None
        try:
            if os.path.exists(cache_path):
                with open(cache_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, list):
                    models = data
        except Exception as e:
            logger.error(f"Ошибка чтения кэша моделей Vosk: {e}")
        if models is None:
            models = VoskModelRegistry.AVAILABLE_MODELS_FALLBACK
        if not models:
            models = VoskModelRegistry.AVAILABLE_MODELS_FALLBACK
        self._apply_models_to_combo(models)

    def _save_models_cache(self, models):
        cache_path = self._get_cache_path()
        try:
            with open(cache_path, "w", encoding="utf-8") as f:
                json.dump(models, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.error(f"Ошибка сохранения кэша моделей Vosk: {e}")

    def _start_models_loader_thread(self):
        if (
            self._models_loader_thread is not None
            and self._models_loader_thread.isRunning()
        ):
            return
        self._models_loader_thread = VoskModelsLoaderThread(self)
        self._models_loader_thread.models_loaded.connect(self._on_models_loaded)
        self._models_loader_thread.error.connect(self._on_models_load_error)
        self._models_loader_thread.start()

    def _ensure_models_loaded(self):
        if self._models_loading or self._models_loaded:
            return
        self._models_loading = True
        self._load_available_vosk_models()

    def _init_models_placeholder(self):
        self.vosk_lang_filter_combo.blockSignals(True)
        self.vosk_lang_filter_combo.clear()
        self.vosk_lang_filter_combo.addItem(
            self.tr("Откройте список для загрузки"), "all"
        )
        self.vosk_lang_filter_combo.blockSignals(False)

        self.vosk_model_selection_combo.blockSignals(True)
        self.vosk_model_selection_combo.clear()
        self.vosk_model_selection_combo.addItem(
            self.tr("Откройте список для загрузки"), None
        )
        self.vosk_model_selection_combo.blockSignals(False)

    def _populate_vosk_options(self):
        logger.debug("Заполнение опций для Vosk...")
        # Языки (это больше информационно, т.к. язык определяется моделью)
        # Можно оставить пустым или добавить популярные, но с оговоркой
        self.vosk_language_combo.addItem("", "auto")
        self.vosk_language_combo.addItem("", "ru")
        self.vosk_language_combo.addItem("", "en")
        # TODO: Возможно, стоит убрать или сделать нередактируемым, если язык жестко привязан к модели
        # Этот комбобокс теперь больше для информации, если модель указана вручную

        # Частоты дискретизации (типичные для Vosk моделей)
        self.vosk_sample_rate_combo.addItem("16000", "16000")
        self.vosk_sample_rate_combo.addItem("8000", "8000")
        self.vosk_sample_rate_combo.addItem(
            "48000", "48000"
        )  # Некоторые модели могут поддерживать
        # TODO: Заполнить актуальными частотами, которые обычно используются с Vosk

        # Режимы работы
        self.vosk_mode_combo.addItem(self.tr("Пакетный (Batch)"), "batch")
        self.vosk_mode_combo.addItem(self.tr("Потоковый (Streaming)"), "streaming")

    def _browse_vosk_model(self):
        # Определяем начальную директорию для диалога
        initial_dir = os.fspath(get_vosk_models_dir())
        current_path = self.vosk_model_path_edit.text()
        if current_path and os.path.exists(current_path):
            if os.path.isdir(current_path):
                initial_dir = current_path
            else:
                initial_dir = os.path.dirname(current_path)

        # Vosk модели обычно это директории
        dir_path = QFileDialog.getExistingDirectory(
            self, self.tr("Выберите папку с моделью Vosk"), initial_dir
        )
        if dir_path:
            self.vosk_model_path_edit.setText(dir_path)
            logger.info(f"Выбрана папка с моделью Vosk: {dir_path}")

    def _update_model_status(self, path: str = None):
        """Обновляет индикатор статуса модели."""
        if path is None:
            path = self.vosk_model_path_edit.text().strip()

        if not path:
            self.model_status_label.setText("")
            self.model_status_label.setToolTip("")
            return

        # Проверяем существование папки и наличие файлов модели
        if os.path.isdir(path):
            # Vosk модель должна содержать определённые файлы
            required_files = ["am/final.mdl", "conf/mfcc.conf"]
            optional_files = ["graph/phones/word_boundary.int", "ivector/final.ie"]

            has_required = any(
                os.path.exists(os.path.join(path, f)) for f in required_files
            )
            has_optional = any(
                os.path.exists(os.path.join(path, f)) for f in optional_files
            )

            if has_required or has_optional:
                self.model_status_label.setText("✅")
                self.model_status_label.setToolTip(self.tr("Модель найдена"))
                self.model_status_label.setStyleSheet("color: green;")
            else:
                self.model_status_label.setText("⚠️")
                self.model_status_label.setToolTip(
                    self.tr("Папка есть, но файлы модели не обнаружены")
                )
                self.model_status_label.setStyleSheet("color: orange;")
        else:
            self.model_status_label.setText("❌")
            self.model_status_label.setToolTip(self.tr("Папка не найдена"))
            self.model_status_label.setStyleSheet("color: red;")

    def _open_models_folder(self):
        """Открывает папку с моделями в проводнике."""
        models_dir = self._get_models_directory()

        if not os.path.exists(models_dir):
            os.makedirs(models_dir, exist_ok=True)

        try:
            if os.name == "nt":  # Windows
                subprocess.run(["explorer", models_dir], check=False)
            elif os.name == "posix":  # Linux/Mac
                subprocess.run(["xdg-open", models_dir], check=False)
            logger.info(f"Открыта папка моделей: {models_dir}")
        except Exception as e:
            logger.error(f"Ошибка открытия папки моделей: {e}")
            QMessageBox.warning(
                self,
                self.tr("Ошибка"),
                self.tr(f"Не удалось открыть папку: {models_dir}"),
            )

    def _get_models_directory(self) -> str:
        """Возвращает путь к директории с моделями."""
        return os.fspath(get_vosk_models_dir())

    def _refresh_installed_models(self):
        """Обновляет список установленных моделей."""
        self.installed_models_list.clear()
        models_dir = self._get_models_directory()

        if not os.path.exists(models_dir):
            return

        try:
            for name in sorted(os.listdir(models_dir)):
                model_path = os.path.join(models_dir, name)
                if os.path.isdir(model_path):
                    # Проверяем, похоже ли это на модель Vosk
                    has_model_files = any(
                        os.path.exists(os.path.join(model_path, f))
                        for f in ["am/final.mdl", "conf/mfcc.conf", "graph", "ivector"]
                    )
                    if has_model_files:
                        # Получаем размер папки
                        size_mb = self._get_folder_size_mb(model_path)
                        item_text = f"{name} ({size_mb:.0f} MB)"
                        from PySide6.QtWidgets import QListWidgetItem

                        item = QListWidgetItem(item_text)
                        item.setData(Qt.UserRole, model_path)
                        self.installed_models_list.addItem(item)
        except Exception as e:
            logger.error(f"Ошибка обновления списка моделей: {e}")

    def _get_folder_size_mb(self, folder_path: str) -> float:
        """Возвращает размер папки в МБ."""
        total_size = 0
        try:
            for dirpath, dirnames, filenames in os.walk(folder_path):
                for filename in filenames:
                    filepath = os.path.join(dirpath, filename)
                    if os.path.isfile(filepath):
                        total_size += os.path.getsize(filepath)
        except Exception:
            pass
        return total_size / (1024 * 1024)

    def _on_installed_model_double_clicked(self, item):
        """Обработчик двойного клика на модели — устанавливает её как текущую."""
        self._use_selected_installed_model()

    def _use_selected_installed_model(self):
        """Устанавливает выбранную модель как текущую."""
        current_item = self.installed_models_list.currentItem()
        if not current_item:
            QMessageBox.warning(
                self, self.tr("Ошибка"), self.tr("Выберите модель из списка")
            )
            return

        model_path = current_item.data(Qt.UserRole)
        if model_path and os.path.exists(model_path):
            self.vosk_model_path_edit.setText(model_path)
            logger.info(f"Выбрана установленная модель: {model_path}")

    def _delete_selected_installed_model(self):
        """Удаляет выбранную модель."""
        current_item = self.installed_models_list.currentItem()
        if not current_item:
            QMessageBox.warning(
                self, self.tr("Ошибка"), self.tr("Выберите модель из списка")
            )
            return

        model_path = current_item.data(Qt.UserRole)
        model_name = os.path.basename(model_path)

        reply = QMessageBox.question(
            self,
            self.tr("Подтверждение удаления"),
            self.tr(
                f"Вы уверены, что хотите удалить модель '{model_name}'?\n\nЭто действие нельзя отменить."
            ),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )

        if reply == QMessageBox.Yes:
            try:
                shutil.rmtree(model_path)
                logger.info(f"Удалена модель: {model_path}")
                self._refresh_installed_models()

                # Если удалённая модель была текущей, очищаем путь
                if self.vosk_model_path_edit.text() == model_path:
                    self.vosk_model_path_edit.clear()

                QMessageBox.information(
                    self, self.tr("Успех"), self.tr(f"Модель '{model_name}' удалена")
                )
            except Exception as e:
                logger.error(f"Ошибка удаления модели: {e}")
                QMessageBox.critical(
                    self, self.tr("Ошибка"), self.tr(f"Не удалось удалить модель: {e}")
                )

    def get_settings(self) -> dict:
        model_path = self.vosk_model_path_edit.text().strip()
        if not model_path:
            logger.warning("Путь к модели Vosk не указан.")

        config = {
            "model_path": model_path,
            "language": self.vosk_language_combo.currentData(),
            "sample_rate": int(self.vosk_sample_rate_combo.currentData()),
            "mode": self.vosk_mode_combo.currentData() or "batch",
            # Настройки пунктуации
            "punctuation_enabled": self.punctuation_enabled_checkbox.isChecked(),
            "punctuation_model_path": self.punctuation_model_path_edit.text().strip(),
        }
        return config

    def set_settings(self, config: dict):
        self.vosk_model_path_edit.setText(config.get("model_path", ""))

        lang = config.get("language", "auto")
        index = self.vosk_language_combo.findData(lang)
        if index != -1:
            self.vosk_language_combo.setCurrentIndex(index)

        sample_rate = str(config.get("sample_rate", "16000"))
        index = self.vosk_sample_rate_combo.findData(sample_rate)
        if index != -1:
            self.vosk_sample_rate_combo.setCurrentIndex(index)

        mode = config.get("mode", "streaming")
        index = self.vosk_mode_combo.findData(mode)
        if index != -1:
            self.vosk_mode_combo.setCurrentIndex(index)

        # Настройки пунктуации
        self.punctuation_enabled_checkbox.setChecked(
            config.get("punctuation_enabled", False)
        )
        self.punctuation_model_path_edit.setText(
            config.get("punctuation_model_path", "")
        )
        self._update_punctuation_ui_state()

        logger.debug(f"Настройки Vosk загружены: {config}")

    def is_valid(self) -> bool:
        model_path = self.vosk_model_path_edit.text().strip()
        if not model_path:
            logger.warning("[Vosk] Путь к модели не указан")
            QMessageBox.warning(
                self, self.tr("Ошибка Vosk"), self.tr("Укажите путь к модели Vosk.")
            )
            return False
        if not os.path.exists(model_path):
            logger.warning(f"[Vosk] Путь к модели не существует: {model_path}")
            QMessageBox.warning(
                self,
                self.tr("Ошибка Vosk"),
                self.tr(
                    "Указанный путь к модели Vosk не существует: {}\n\n"
                    "Скачайте модель распознавания (STT) в разделе 'Скачивание модели'."
                ).format(model_path),
            )
            return False
        if not os.path.isdir(model_path):
            logger.warning(f"[Vosk] Путь к модели не является папкой: {model_path}")
            QMessageBox.warning(
                self,
                self.tr("Ошибка Vosk"),
                self.tr("Указанный путь к модели Vosk не является папкой: {}").format(
                    model_path
                ),
            )
            return False

        # Проверка наличия ключевых файлов модели (пример)
        # conf_path = os.path.join(model_path, "conf", "model.conf") # или mfcc.conf
        # am_path = os.path.join(model_path, "am", "final.mdl")
        # if not os.path.exists(conf_path) or not os.path.exists(am_path):
        #     QMessageBox.warning(self, "Ошибка Vosk", f"Папка {model_path} не содержит ожидаемых файлов модели Vosk.")
        #     return False

        logger.info(f"[Vosk] Проверка пути к модели: {model_path} - OK")
        return True

    def save_specific_settings(self, settings: "SettingsManager"):
        """Сохраняет специфичные для Vosk настройки (внутри voice_recognition.vosk)."""
        mode = self.vosk_mode_combo.currentData() or "batch"
        punctuation_enabled = self.punctuation_enabled_checkbox.isChecked()
        punctuation_model_path = self.punctuation_model_path_edit.text().strip()

        # Если пунктуация включена, проверяем загрузку модели
        if punctuation_enabled:
            if not self._validate_and_preload_punctuation_model(punctuation_model_path):
                # Если модель не загрузилась, отключаем пунктуацию
                punctuation_enabled = False
                self.punctuation_enabled_checkbox.setChecked(False)
                self._update_punctuation_ui_state()

        vosk_config = {
            "model_path": self.vosk_model_path_edit.text().strip(),
            "language": self.vosk_language_combo.currentData() or "auto",
            "sample_rate": int(self.vosk_sample_rate_combo.currentData() or 16000),
            "mode": mode,
            # Настройки пунктуации
            "punctuation_enabled": punctuation_enabled,
            "punctuation_model_path": punctuation_model_path,
        }
        settings.update_settings({"voice_recognition": {"vosk": vosk_config}})
        save_recording_limit(
            settings,
            "vosk",
            self.recording_max_duration_spin.value(),
        )

        # Также сохраняем mode в legacy ключ для обратной совместимости
        settings.update_settings({"vosk": {"mode": mode}})

        logger.info(
            f"Специфичные настройки Vosk сохранены, mode={mode}, punctuation_enabled={punctuation_enabled}"
        )

    def _validate_and_preload_punctuation_model(self, model_path: str) -> bool:
        """
        Проверяет и предзагружает модель пунктуации в RAM с отображением диалога прогресса.

        Returns:
            True если модель загружена успешно, False если произошла ошибка
        """
        try:
            from voice_control.ui.settings_tabs.punctuation_model_loader import (
                load_punctuation_model_with_dialog,
            )

            # Определяем язык из текущих настроек
            language = self.vosk_language_combo.currentData() or "ru"
            if language == "auto":
                language = "ru"  # Fallback на русский

            logger.info(
                f"[Пунктуация] Предзагрузка модели с диалогом: path='{model_path}', language='{language}'"
            )

            # Загружаем модель с отображением диалога прогресса
            success, restorer = load_punctuation_model_with_dialog(
                model_path=(
                    model_path if model_path and os.path.exists(model_path) else None
                ),
                language=language,
                parent=self,
            )

            if success and restorer:
                model_type = (
                    "recasepunc"
                    if hasattr(restorer, "_predictor") and restorer._predictor
                    else "HuggingFace"
                )
                logger.info(
                    f"[Пунктуация] ML модель ({model_type}) успешно загружена в RAM"
                )
                return True
            else:
                logger.warning("[Пунктуация] Загрузка модели отменена или не удалась")
                return False

        except ImportError as e:
            error_msg = f"Модуль пунктуации недоступен: {e}"
            logger.error(f"[Пунктуация] {error_msg}")
            QMessageBox.critical(
                self,
                self.tr("Ошибка загрузки модели пунктуации"),
                self.tr(
                    "Не удалось загрузить модуль пунктуации.\n\n"
                    "Убедитесь, что установлены зависимости:\n"
                    "pip install transformers torch\n\n"
                    f"Ошибка: {e}"
                ),
            )
            return False

        except Exception as e:
            error_msg = f"Ошибка загрузки модели пунктуации: {e}"
            logger.error(f"[Пунктуация] {error_msg}", exc_info=True)
            QMessageBox.critical(
                self,
                self.tr("Ошибка загрузки модели пунктуации"),
                self.tr(
                    "Не удалось загрузить модель пунктуации в память.\n\n"
                    "Возможные причины:\n"
                    "• Модель не скачана — скачайте модель RU/EN/DE\n"
                    "• Недостаточно RAM — требуется ~1.5 GB\n"
                    "• Повреждённые файлы модели\n\n"
                    f"Ошибка: {e}"
                ),
            )
            return False

    def load_specific_settings(self, settings: "SettingsManager"):
        """Загружает специфичные для Vosk настройки из voice_recognition.vosk."""
        vosk_settings, legacy_keys = resolve_vosk_settings(
            settings,
            default_mode="streaming",
        )
        if legacy_keys:
            logger.info(
                "Vosk settings tab loaded legacy keys via compatibility helper: %s",
                ", ".join(legacy_keys),
            )
        model_path = vosk_settings.get("model_path", "")
        self.vosk_model_path_edit.setText(model_path)

        lang_code = vosk_settings.get("language", "auto")
        idx_lang = self.vosk_language_combo.findData(lang_code)
        if idx_lang != -1:
            self.vosk_language_combo.setCurrentIndex(idx_lang)

        sr_value = str(vosk_settings.get("sample_rate", 16000))
        idx_sr = self.vosk_sample_rate_combo.findData(sr_value)
        if idx_sr != -1:
            self.vosk_sample_rate_combo.setCurrentIndex(idx_sr)

        mode = vosk_settings.get("mode", "streaming")
        idx_mode = self.vosk_mode_combo.findData(mode)
        if idx_mode != -1:
            self.vosk_mode_combo.setCurrentIndex(idx_mode)

        # Настройки пунктуации
        self.punctuation_enabled_checkbox.setChecked(
            vosk_settings.get("punctuation_enabled", False)
        )
        self.punctuation_model_path_edit.setText(
            vosk_settings.get("punctuation_model_path", "")
        )
        self._update_punctuation_ui_state()
        self._refresh_punctuation_models()
        load_recording_limit(self, settings, "vosk")

        logger.info(f"Специфичные настройки Vosk загружены, mode={mode}")

    MODELS_URL = "https://alphacephei.com/vosk/models/model-list.json"  # Предполагаемый URL списка моделей
    # Реальные ссылки на модели могут отличаться, это для примера
    # Пример структуры model-list.json:
    # [
    #   {"name": "vosk-model-small-ru-0.22", "url": "https://alphacephei.com/vosk/models/vosk-model-small-ru-0.22.zip", "lang": "ru", "size_mb": 45},
    #   {"name": "vosk-model-small-en-us-0.15", "url": "https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip", "lang": "en-us", "size_mb": 40}
    # ]
    # На сайте https://alphacephei.com/vosk/models нет прямого JSON, придется парсить HTML или найти другой источник
    # Пока что используем заглушку, если не удастся получить реальный список
    # Список доступных моделей перенесен в VoskModelRegistry

    def _load_available_vosk_models(self):
        self._load_cached_models()
        self._start_models_loader_thread()

    def _on_models_loaded(self, models):
        if not isinstance(models, list):
            return
        logger.info(f"Загружен список из {len(models)} моделей Vosk.")
        self._save_models_cache(models)
        self._apply_models_to_combo(models)
        self._models_loaded = True
        self._models_loading = False

    def _on_models_load_error(self, message):
        logger.error(f"Ошибка фоновой загрузки списка моделей Vosk: {message}")
        QMessageBox.critical(
            self,
            self.tr("Ошибка загрузки моделей"),
            self.tr(
                "Не удалось загрузить список моделей Vosk.\nБудет использован сохранённый или встроенный список.\n\nОшибка: {}"
            ).format(message),
        )
        self._models_loading = False

    def _update_model_path_from_selection(self, index):
        model_data = self.vosk_model_selection_combo.itemData(index)
        if model_data:
            # Используем метод из реестра для получения пути
            models_dir = VoskModelRegistry.get_project_models_dir()
            target_model_path = os.path.join(models_dir, model_data["model_dir_name"])
            self.vosk_model_path_edit.setText(target_model_path)
            # Также можно обновить язык и частоту, если они есть в model_data
            lang_index = self.vosk_language_combo.findData(
                model_data.get("lang", "auto")
            )
            if lang_index != -1:
                self.vosk_language_combo.setCurrentIndex(lang_index)
            # Частота дискретизации обычно 16000 для большинства моделей, можно добавить в model_data если нужно

    def _find_recommended_model(self, lang_code: str) -> dict:
        """Находит рекомендуемую модель для заданного языка (предпочтительно 'small')."""
        try:
            for model in self.available_models:
                if (
                    model.get("lang", "").startswith(lang_code)
                    and "small" in model.get("name", "").lower()
                ):
                    return model
        except Exception:
            pass
        # Fallback на рекомендуемые стабильные модели
        if lang_code == "ru":
            return {
                "name": "vosk-model-small-ru-0.22",
                "url": "https://alphacephei.com/vosk/models/vosk-model-small-ru-0.22.zip",
                "model_dir_name": "vosk-model-small-ru-0.22",
                "lang": "ru",
                "size_mb": 45,
            }
        # en-us как чаще всего используемая для английского
        return {
            "name": "vosk-model-small-en-us-0.15",
            "url": "https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip",
            "model_dir_name": "vosk-model-small-en-us-0.15",
            "lang": "en-us",
            "size_mb": 40,
        }

    def _start_download_model(self, model_data: dict):
        """Запускает скачивание указанной модели, повторно используя текущую логику скачивания."""
        if not model_data or "url" not in model_data:
            QMessageBox.warning(
                self,
                self.tr("Ошибка"),
                self.tr("Не удалось определить данные модели для скачивания."),
            )
            return

        model_url = model_data["url"]
        model_name = model_data["name"]
        model_dir_name = model_data["model_dir_name"]

        download_dir = VoskModelRegistry.get_project_models_dir()
        os.makedirs(download_dir, exist_ok=True)

        target_model_path = os.path.join(download_dir, model_dir_name)

        if os.path.exists(target_model_path):
            reply = QMessageBox.question(
                self,
                self.tr("Модель существует"),
                self.tr("Папка с моделью '{}' уже существует. Перекачать?").format(
                    model_dir_name
                ),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply == QMessageBox.No:
                self.vosk_model_path_edit.setText(target_model_path)
                return
            else:
                try:
                    shutil.rmtree(target_model_path)
                    logger.info(
                        f"Удалена существующая папка модели: {target_model_path}"
                    )
                except Exception as e:
                    QMessageBox.critical(
                        self,
                        self.tr("Ошибка удаления"),
                        self.tr(
                            "Не удалось удалить существующую папку модели: {}"
                        ).format(e),
                    )
                    return

        self.vosk_download_model_button.setEnabled(False)
        self.vosk_download_progress_bar.setVisible(True)
        self.vosk_download_progress_bar.setValue(0)

        self.download_thread = VoskModelDownloader(
            model_url, download_dir, model_name, model_dir_name
        )
        self.download_thread.progress.connect(self.vosk_download_progress_bar.setValue)
        self.download_thread.finished_signal.connect(self._on_download_finished)
        self.download_thread.error_signal.connect(self._on_download_error)
        self.download_thread.start()

    def _quick_download_ru_model(self):
        model = self._find_recommended_model("ru")
        self._start_download_model(model)

    def _quick_download_en_model(self):
        model = self._find_recommended_model("en")
        self._start_download_model(model)

    def _open_quick_help(self):
        """Открывает диалог быстрой справки по моделям Vosk."""
        dlg = QDialog(self)
        dlg.setWindowTitle(self.tr("Быстрая справка по моделям Vosk"))
        lay = QVBoxLayout(dlg)
        label = QLabel()
        label.setTextFormat(Qt.RichText)
        label.setOpenExternalLinks(True)
        label.setText(self.tr("""
            <h3>Выбор модели Vosk</h3>
            <p>Для слабого/среднего ПК рекомендуются <b>small</b> модели (меньше памяти, быстрее запускаются):</p>
            <ul>
              <li><b>Русский:</b> vosk-model-small-ru-0.22 (45 MB)</li>
              <li><b>Английский (US):</b> vosk-model-small-en-us-0.15 (40 MB)</li>
            </ul>
            <p>Более крупные модели (<b>large</b>) дают выше точность, но требуют больше RAM/CPU.</p>
            <p>Список официальных моделей: <a href="https://alphacephei.com/vosk/models">alphacephei.com/vosk/models</a></p>
            <p>Официальная документация по установке: <a href="https://alphacephei.com/vosk/install">alphacephei.com/vosk/install</a></p>
            """))
        lay.addWidget(label)
        close_btn = QPushButton(self.tr("Закрыть"))
        close_btn.clicked.connect(dlg.accept)
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_row.addWidget(close_btn)
        lay.addLayout(btn_row)
        dlg.exec()

    def _download_selected_vosk_model(self):
        current_index = self.vosk_model_selection_combo.currentIndex()
        if current_index <= 0:  # Пропускаем "Выберите модель..."
            QMessageBox.information(
                self,
                self.tr("Скачивание модели"),
                self.tr("Пожалуйста, выберите модель для скачивания."),
            )
            return

        model_data = self.vosk_model_selection_combo.itemData(current_index)
        model_url = model_data["url"]
        model_name = model_data["name"]
        model_dir_name = model_data["model_dir_name"]

        # Используем метод из реестра для получения директории моделей
        download_dir = VoskModelRegistry.get_project_models_dir()
        os.makedirs(download_dir, exist_ok=True)

        target_model_path = os.path.join(download_dir, model_dir_name)

        if os.path.exists(target_model_path):
            reply = QMessageBox.question(
                self,
                self.tr("Модель существует"),
                self.tr("Папка с моделью '{}' уже существует. Перекачать?").format(
                    model_dir_name
                ),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply == QMessageBox.No:
                self.vosk_model_path_edit.setText(
                    target_model_path
                )  # Установить путь к существующей
                return
            else:
                try:
                    shutil.rmtree(target_model_path)
                    logger.info(
                        f"Удалена существующая папка модели: {target_model_path}"
                    )
                except Exception as e:
                    QMessageBox.critical(
                        self,
                        self.tr("Ошибка удаления"),
                        self.tr(
                            "Не удалось удалить существующую папку модели: {}"
                        ).format(e),
                    )
                    return

        self.vosk_download_model_button.setEnabled(False)
        self.vosk_download_progress_bar.setVisible(True)
        self.vosk_download_progress_bar.setValue(0)

        self.download_thread = VoskModelDownloader(
            model_url, download_dir, model_name, model_dir_name
        )
        self.download_thread.progress.connect(self.vosk_download_progress_bar.setValue)
        self.download_thread.finished_signal.connect(self._on_download_finished)
        self.download_thread.error_signal.connect(self._on_download_error)
        self.download_thread.start()

    def _on_download_finished(self, final_model_path):
        self.vosk_download_model_button.setEnabled(True)
        self.vosk_download_progress_bar.setVisible(False)
        QMessageBox.information(
            self,
            self.tr("Скачивание завершено"),
            self.tr("Модель '{}' успешно скачана и распакована в:\n{}").format(
                os.path.basename(final_model_path), final_model_path
            ),
        )
        self.vosk_model_path_edit.setText(final_model_path)
        # Обновляем язык, если он есть в данных модели
        current_index = self.vosk_model_selection_combo.currentIndex()
        if current_index > 0:
            model_data = self.vosk_model_selection_combo.itemData(current_index)
            lang_code = model_data.get("lang", "auto")
            lang_idx = self.vosk_language_combo.findData(lang_code)
            if lang_idx != -1:
                self.vosk_language_combo.setCurrentIndex(lang_idx)

    def _on_download_error(self, error_message):
        self.vosk_download_model_button.setEnabled(True)
        self.vosk_download_progress_bar.setVisible(False)
        QMessageBox.critical(
            self,
            self.tr("Ошибка скачивания"),
            self.tr("Не удалось скачать модель:\n{}").format(error_message),
        )

    def _test_model_loading(self):
        """Тестирует загрузку модели с отображением диалога прогресса."""
        model_path = self.vosk_model_path_edit.text().strip()
        if not model_path:
            QMessageBox.warning(
                self,
                self.tr("Ошибка"),
                self.tr("Укажите путь к модели для тестирования."),
            )
            return

        # Проверяем валидность пути перед тестированием
        is_valid, error_msg = VoskModelTester.validate_model_path(model_path)
        if not is_valid:
            QMessageBox.warning(self, self.tr("Ошибка модели"), error_msg)
            return

        # Запускаем тестирование с диалогом прогресса
        success, model, recognizer = VoskModelTester.test_model_loading(
            model_path, self
        )

        if success:
            QMessageBox.information(
                self,
                self.tr("Тест успешен"),
                self.tr(
                    "Модель '{}' успешно загружена в память!\n\nМодель готова к использованию для распознавания речи."
                ).format(os.path.basename(model_path)),
            )
        else:
            QMessageBox.warning(
                self,
                self.tr("Тест не пройден"),
                self.tr("Загрузка модели была отменена или произошла ошибка."),
            )

    # Класс ModelDownloadThread перенесен в vosk_model_downloader.py

    # ===== Методы для работы с пунктуацией =====

    def _get_models_directory(self) -> str:
        """Возвращает путь к директории моделей (используется для пунктуации и других моделей)."""
        return os.fspath(get_vosk_models_dir())

    def _on_punctuation_enabled_changed(self, state):
        """Обработчик изменения состояния checkbox пунктуации."""
        self._update_punctuation_ui_state()
        # Показываем предупреждение, если включили пунктуацию, но нет моделей
        if state and self.punctuation_enabled_checkbox.isChecked():
            self._check_punctuation_model_available()

    def _check_punctuation_model_available(self):
        """Проверяет наличие модели пунктуации и показывает предупреждение."""
        model_path = self.punctuation_model_path_edit.text().strip()
        has_installed_models = self.installed_punctuation_list.count() > 0

        if not model_path and not has_installed_models:
            # Нет модели и нет установленных — показываем предупреждение
            QMessageBox.warning(
                self,
                self.tr("Модель пунктуации не найдена"),
                self.tr(
                    "Пунктуация включена, но модели не установлены.\n\n"
                    "Скачайте модель для нужного языка (RU/EN/DE) с помощью кнопок ниже.\n"
                    "Каждая модель занимает ~500-600 MB."
                ),
            )

    def _update_punctuation_ui_state(self):
        """Обновляет состояние UI элементов пунктуации."""
        enabled = self.punctuation_enabled_checkbox.isChecked()
        self.punctuation_model_path_edit.setEnabled(enabled)
        self.punctuation_browse_button.setEnabled(enabled)
        self.installed_punctuation_list.setEnabled(enabled)
        self.use_punctuation_button.setEnabled(enabled)
        self.download_punctuation_ru_button.setEnabled(enabled)
        self.download_punctuation_en_button.setEnabled(enabled)
        if hasattr(self, "download_punctuation_de_button"):
            self.download_punctuation_de_button.setEnabled(enabled)
        self.refresh_punctuation_button.setEnabled(enabled)

        # Обновляем индикатор статуса
        if enabled:
            model_path = self.punctuation_model_path_edit.text().strip()
            has_installed = self.installed_punctuation_list.count() > 0
            if model_path and os.path.exists(model_path):
                self.punctuation_status_label.setText("✅")
                self.punctuation_status_label.setStyleSheet("color: green;")
                self.punctuation_status_label.setToolTip(self.tr("Модель задана"))
            elif has_installed:
                self.punctuation_status_label.setText("⚠️")
                self.punctuation_status_label.setStyleSheet("color: orange;")
                self.punctuation_status_label.setToolTip(
                    self.tr("Выберите модель из списка установленных")
                )
            else:
                self.punctuation_status_label.setText("❌")
                self.punctuation_status_label.setStyleSheet("color: red;")
                self.punctuation_status_label.setToolTip(
                    self.tr("Модель не найдена! Скачайте модель RU/EN/DE")
                )
        else:
            self.punctuation_status_label.setText("")
            self.punctuation_status_label.setToolTip("")

    def _browse_punctuation_model(self):
        """Открывает диалог выбора папки с моделью пунктуации."""
        initial_dir = self._get_models_directory()
        current_path = self.punctuation_model_path_edit.text()
        if current_path and os.path.exists(current_path):
            initial_dir = (
                current_path
                if os.path.isdir(current_path)
                else os.path.dirname(current_path)
            )

        dir_path = QFileDialog.getExistingDirectory(
            self, self.tr("Выберите папку с моделью recasepunc"), initial_dir
        )
        if dir_path:
            self.punctuation_model_path_edit.setText(dir_path)
            logger.info(f"Выбрана модель пунктуации: {dir_path}")

    def _update_punctuation_model_status(self, path: str = None):
        """Обновляет индикатор статуса модели пунктуации."""
        if path is None:
            path = self.punctuation_model_path_edit.text().strip()

        if not path:
            self.punctuation_status_label.setText("")
            return

        if os.path.isdir(path):
            # Проверяем наличие файлов модели recasepunc
            has_checkpoint = any(
                os.path.exists(os.path.join(path, f))
                for f in ["checkpoint", "model.pt", "pytorch_model.bin"]
            )
            if has_checkpoint:
                self.punctuation_status_label.setText("✅")
                self.punctuation_status_label.setStyleSheet("color: green;")
            else:
                self.punctuation_status_label.setText("⚠️")
                self.punctuation_status_label.setStyleSheet("color: orange;")
        else:
            self.punctuation_status_label.setText("❌")
            self.punctuation_status_label.setStyleSheet("color: red;")

    def _refresh_punctuation_models(self):
        """Обновляет список установленных моделей пунктуации."""
        self.installed_punctuation_list.clear()
        models_dir = self._get_models_directory()

        if not os.path.exists(models_dir):
            return

        from PySide6.QtWidgets import QListWidgetItem

        for name in sorted(os.listdir(models_dir)):
            if "recasepunc" in name.lower():
                model_path = os.path.join(models_dir, name)
                if os.path.isdir(model_path):
                    size_mb = self._get_folder_size_mb(model_path)
                    item_text = f"{name} ({size_mb:.0f} MB)"
                    item = QListWidgetItem(item_text)
                    item.setData(Qt.UserRole, model_path)
                    self.installed_punctuation_list.addItem(item)

    def _use_selected_punctuation_model(self, item=None):
        """Устанавливает выбранную модель пунктуации."""
        if item is None:
            # Пробуем получить выбранный элемент разными способами
            selected_items = self.installed_punctuation_list.selectedItems()
            if selected_items:
                item = selected_items[0]
            else:
                item = self.installed_punctuation_list.currentItem()

        if not item:
            QMessageBox.warning(
                self, self.tr("Ошибка"), self.tr("Выберите модель пунктуации из списка")
            )
            return

        model_path = item.data(Qt.UserRole)
        if model_path and os.path.exists(model_path):
            self.punctuation_model_path_edit.setText(model_path)
            # Автоматически включаем пунктуацию при выборе модели
            self.punctuation_enabled_checkbox.setChecked(True)
            self._update_punctuation_ui_state()
            logger.info(f"Выбрана модель пунктуации: {model_path}")
        else:
            QMessageBox.warning(
                self,
                self.tr("Ошибка"),
                self.tr("Путь к модели недействителен: {}").format(model_path),
            )

    def _download_punctuation_model(self, language: str):
        """Скачивает модель пунктуации для указанного языка."""
        from voice_control.utils.vosk_model_downloader import RECASEPUNC_MODELS

        if language not in RECASEPUNC_MODELS:
            QMessageBox.warning(
                self,
                self.tr("Ошибка"),
                self.tr(f"Модель пунктуации для языка '{language}' не найдена"),
            )
            return

        model_info = RECASEPUNC_MODELS[language]
        model_url = model_info["url"]
        model_name = model_info["name"]

        download_dir = self._get_models_directory()
        os.makedirs(download_dir, exist_ok=True)

        target_path = os.path.join(download_dir, model_name)

        if os.path.exists(target_path):
            reply = QMessageBox.question(
                self,
                self.tr("Модель существует"),
                self.tr(f"Модель '{model_name}' уже существует. Перекачать?"),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply == QMessageBox.No:
                self.punctuation_model_path_edit.setText(target_path)
                self.punctuation_enabled_checkbox.setChecked(True)
                return
            else:
                shutil.rmtree(target_path)

        # Используем существующий загрузчик
        self.punctuation_progress_bar.setVisible(True)
        self.punctuation_progress_bar.setValue(0)
        self.download_punctuation_ru_button.setEnabled(False)
        self.download_punctuation_en_button.setEnabled(False)

        self._punctuation_download_thread = VoskModelDownloader(
            model_url, download_dir, model_name, model_name
        )
        self._punctuation_download_thread.progress.connect(
            self.punctuation_progress_bar.setValue
        )
        self._punctuation_download_thread.finished_signal.connect(
            self._on_punctuation_download_finished
        )
        self._punctuation_download_thread.error_signal.connect(
            self._on_punctuation_download_error
        )
        self._punctuation_download_thread.start()

    def _on_punctuation_download_finished(self, model_path):
        """Обработчик завершения загрузки модели пунктуации."""
        self.punctuation_progress_bar.setVisible(False)
        self.download_punctuation_ru_button.setEnabled(True)
        self.download_punctuation_en_button.setEnabled(True)

        self.punctuation_model_path_edit.setText(model_path)
        self.punctuation_enabled_checkbox.setChecked(True)
        self._refresh_punctuation_models()

        QMessageBox.information(
            self,
            self.tr("Загрузка завершена"),
            self.tr(
                f"Модель пунктуации успешно загружена:\n{os.path.basename(model_path)}"
            ),
        )

    def _on_punctuation_download_error(self, error_message):
        """Обработчик ошибки загрузки модели пунктуации."""
        self.punctuation_progress_bar.setVisible(False)
        self.download_punctuation_ru_button.setEnabled(True)
        self.download_punctuation_en_button.setEnabled(True)

        QMessageBox.critical(
            self,
            self.tr("Ошибка загрузки"),
            self.tr(f"Не удалось скачать модель пунктуации:\n{error_message}"),
        )

    def _update_ram_usage(self):
        """Обновляет отображение использования RAM моделями."""
        try:
            import psutil

            # Получаем использование памяти текущим процессом
            process = psutil.Process()
            memory_info = process.memory_info()

            # RSS (Resident Set Size) - фактически используемая память
            rss_mb = memory_info.rss / (1024 * 1024)

            # Определяем статус загруженных моделей
            models_status = []

            # Проверяем Vosk модель
            try:
                from voice_control.utils.vosk_model_loader import VoskModelLoader

                if (
                    hasattr(VoskModelLoader, "_current_model")
                    and VoskModelLoader._current_model is not None
                ):
                    vosk_path = getattr(VoskModelLoader, "_current_model_path", None)
                    model_name = os.path.basename(vosk_path) if vosk_path else "Vosk"
                    models_status.append(f"🎤 {model_name}")
            except (ImportError, AttributeError):
                pass

            # Проверяем модель пунктуации
            try:
                from voice_control.utils.punctuation_restorer import PunctuationRestorer

                if PunctuationRestorer._model_loaded:
                    punc_path = PunctuationRestorer._loaded_model_path or "punctuation"
                    punc_name = (
                        os.path.basename(punc_path)
                        if punc_path and os.path.exists(punc_path)
                        else "Punctuation"
                    )
                    models_status.append(f"🔤 {punc_name}")
            except (ImportError, AttributeError):
                pass

            # Формируем текст
            if models_status:
                models_text = ", ".join(models_status)
                text = f"🧠 {rss_mb:.0f} MB ({models_text})"
                color = (
                    "#388E3C"
                    if rss_mb < 2000
                    else "#F57C00" if rss_mb < 4000 else "#D32F2F"
                )
            else:
                text = f"🧠 {rss_mb:.0f} MB (модели не загружены)"
                color = "#666"

            self.ram_usage_label.setText(text)
            self.ram_usage_label.setStyleSheet(f"color: {color}; font-size: 11px;")

        except ImportError:
            self.ram_usage_label.setText(self.tr("🧠 RAM: psutil не установлен"))
            self.ram_usage_label.setStyleSheet("color: #999; font-size: 11px;")
        except Exception as e:
            logger.debug(f"Ошибка обновления RAM: {e}")
            self.ram_usage_label.setText(self.tr("🧠 RAM: ошибка"))


if __name__ == "__main__":
    from PySide6.QtWidgets import QApplication
    import sys

    logging.basicConfig(level=logging.DEBUG)

    app = QApplication(sys.argv)
    app.setStyleSheet(
        "QSpinBox, QDoubleSpinBox { max-width: 120px; }\n"
        "QComboBox { min-width: 0px; qproperty-sizeAdjustPolicy: AdjustToContents; qproperty-minimumContentsLength: 0; }"
    )
    window = VoskSettingsTab()
    window.setWindowTitle(window.tr("Тест вкладки настроек Vosk"))
    window.show()
    sys.exit(app.exec())
