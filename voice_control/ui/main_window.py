"""
Главное окно для графического интерфейса распознавания речи.
"""

import os
import sys
import logging
from typing import Dict, Any, List, Optional, Tuple, Union

from PySide6.QtWidgets import (
    QDialog,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QTabWidget,
    QStatusBar,
    QPushButton,
)
from PySide6.QtCore import Qt, Slot

# Импортируем наши модули
from optional_features.registry import get_optional_feature_registry
from settings_modules.tabs.main_settings_tab import MainSettingsTab
from voice_control.ui.settings_tab import SettingsTabRecognizer
from voice_control.ui.recognition_tab import RecognitionTab
from voice_control.ui.info_tab import InfoTab


from voice_control.recognizers.yandex_recognizer import YandexSpeechRecognizer
from translation_manager import get_translation_manager
from settings_modules.settings_manager import SettingsManager

# Настройка логирования
logger = logging.getLogger(__name__)
_MONETIZATION_TAB_UNAVAILABLE_LOGGED = False


def _log_monetization_tab_unavailable_once(reason: str = "") -> None:
    global _MONETIZATION_TAB_UNAVAILABLE_LOGGED
    if _MONETIZATION_TAB_UNAVAILABLE_LOGGED:
        return
    _MONETIZATION_TAB_UNAVAILABLE_LOGGED = True
    text = "Monetization components not available"
    details = str(reason or "").strip()
    if details:
        logger.info("%s: %s", text, details)
    else:
        logger.info(text)


class SpeechRecognitionWidget(QWidget):
    """
    Виджет для распознавания речи с использованием Яндекс SpeechKit.
    """

    def __init__(self, settings_manager, parent=None):
        """
        Инициализация виджета распознавания речи.

        Args:
            settings_manager: Менеджер настроек
            parent: Родительский виджет (по умолчанию None)
        """
        super().__init__(parent)
        self.settings_manager = settings_manager
        self.optional_features = get_optional_feature_registry()

        # Инициализация компонентов
        self.init_ui()

    def init_ui(self):
        """Инициализация пользовательского интерфейса."""
        # Главный макет
        main_layout = QVBoxLayout(self)

        # Создаем вкладки
        self.tab_widget = QTabWidget()

        # Вкладка основных настроек
        self.main_settings_tab = MainSettingsTab(self.settings_manager)
        self.main_settings_tab.settings_changed.connect(self.on_main_settings_changed)

        # Вкладка настроек
        self.settings_tab = SettingsTabRecognizer()
        self.settings_tab.settings_applied.connect(self.on_settings_applied)

        # Вкладка распознавания
        self.recognition_tab = RecognitionTab(self.settings_manager)

        # Вкладка информации
        self.info_tab = InfoTab()

        # Вкладка монетизации
        monetization_tab_binding = self.optional_features.voice_monetization_tab
        if not monetization_tab_binding.available:
            _log_monetization_tab_unavailable_once(monetization_tab_binding.reason)
        self.monetization_tab = monetization_tab_binding.cls()

        self.tab_widget.addTab(self.main_settings_tab, "")
        self.tab_widget.addTab(self.settings_tab, "")
        self.tab_widget.addTab(self.recognition_tab, "")
        self.tab_widget.addTab(self.monetization_tab, "")
        self.tab_widget.addTab(self.info_tab, "")

        main_layout.addWidget(self.tab_widget)

        self.retranslate_ui()

    def retranslate_ui(self):
        """Обновляет тексты вкладок и их содержимое."""
        self.tab_widget.setTabText(0, self.tr("Основные"))
        self.tab_widget.setTabText(1, self.tr("Настройки"))
        self.tab_widget.setTabText(2, self.tr("Распознавание"))
        self.tab_widget.setTabText(3, self.tr("Монетизация"))
        self.tab_widget.setTabText(4, self.tr("Информация"))

        # Обновляем перевод в дочерних вкладках
        self.main_settings_tab.retranslate_ui()
        self.settings_tab.retranslate_ui()
        self.recognition_tab.retranslate_ui()
        self.monetization_tab.retranslate_ui()
        self.info_tab.retranslate_ui()

    @Slot(dict)
    def on_main_settings_changed(self, settings):
        """
        Обработчик изменения настроек в основной вкладке.

        Args:
            settings: Словарь с измененными настройками
        """
        self.settings_manager.update_settings(settings)
        logger.debug(f"Основные настройки обновлены: {settings}")

    @Slot(YandexSpeechRecognizer)
    def on_settings_applied(self, recognizer: YandexSpeechRecognizer):
        """
        Обработчик применения настроек.

        Args:
            recognizer: Распознаватель речи
        """
        # Передаем распознаватель в вкладку распознавания
        self.recognition_tab.set_recognizer(recognizer)

        # Переключаемся на вкладку распознавания
        self.tab_widget.setCurrentIndex(1)


class SpeechRecognitionWindow(QDialog):
    """Главное окно для распознавания речи."""

    def __init__(self, settings_manager=None):
        """Инициализация главного окна."""
        super().__init__()

        # Инициализируем систему переводов
        if settings_manager:
            self.settings_manager = settings_manager
        else:
            self.settings_manager = SettingsManager.instance()
        # Создаем виджет распознавания речи
        self.recognition_widget = SpeechRecognitionWidget(self.settings_manager)

        self.translation_manager = get_translation_manager(
            settings_manager=self.settings_manager
        )
        self.translation_manager.language_changed.connect(self.retranslate_ui)

        # Настройка окна
        self.setWindowTitle(self.tr("Распознавание речи - Яндекс SpeechKit"))
        self.setMinimumSize(800, 600)

        # Создаем кнопки управления
        self.close_button = QPushButton(self.tr("Закрыть"))
        self.close_button.clicked.connect(self.accept)
        self.open_vosk_settings_button = QPushButton(self.tr("Настройки Vosk"))
        self.open_vosk_settings_button.clicked.connect(self.open_vosk_settings)
        self.open_google_settings_button = QPushButton(self.tr("Настройки Google"))
        self.open_google_settings_button.clicked.connect(self.open_google_settings)

        # Основной макет
        layout = QVBoxLayout(self)
        layout.addWidget(self.recognition_widget)
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_row.addWidget(self.open_vosk_settings_button)
        btn_row.addWidget(self.open_google_settings_button)
        btn_row.addWidget(self.close_button)
        layout.addLayout(btn_row)

        self.retranslate_ui()

    def retranslate_ui(self):
        """Обновляет все тексты в окне."""
        self.setWindowTitle(self.tr("Распознавание речи - Яндекс SpeechKit"))

        self.recognition_widget.retranslate_ui()
        logger.info(
            f"Язык интерфейса voice recognition изменен на {self.translation_manager.get_current_language()}"
        )

    def open_vosk_settings(self):
        try:
            self.recognition_widget.tab_widget.setCurrentIndex(1)
            st = getattr(self.recognition_widget, "settings_tab", None)
            if (
                st
                and hasattr(st, "recognizer_type_combo")
                and hasattr(st, "settings_pages")
                and hasattr(st, "stacked_widget")
            ):
                idx = st.recognizer_type_combo.findData("vosk")
                if idx != -1:
                    st.recognizer_type_combo.setCurrentIndex(idx)
                page = st.settings_pages.get("vosk")
                if page:
                    st.stacked_widget.setCurrentWidget(page)
        except Exception:
            pass

    def open_google_settings(self):
        try:
            self.recognition_widget.tab_widget.setCurrentIndex(1)
            st = getattr(self.recognition_widget, "settings_tab", None)
            if (
                st
                and hasattr(st, "recognizer_type_combo")
                and hasattr(st, "settings_pages")
                and hasattr(st, "stacked_widget")
            ):
                idx = st.recognizer_type_combo.findData("google")
                if idx != -1:
                    st.recognizer_type_combo.setCurrentIndex(idx)
                page = st.settings_pages.get("google")
                if page:
                    st.stacked_widget.setCurrentWidget(page)
        except Exception:
            pass
