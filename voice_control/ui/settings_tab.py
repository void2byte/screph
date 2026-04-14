"""
Вкладка настроек для графического интерфейса распознавания речи.
"""

import os
import sys
import logging
from typing import Dict, Any, List, Optional, Tuple, Union, Callable, TYPE_CHECKING

from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QPushButton,
    QLabel,
    QComboBox,
    QLineEdit,
    QTextEdit,
    QGroupBox,
    QFormLayout,
    QRadioButton,
    QButtonGroup,
    QMessageBox,
    QStackedWidget,
    QFileDialog,
    QScrollArea,
    QFrame,
)
from PySide6.QtCore import Qt, Signal
from voice_control.recognizers.vosk_recognizer import VOSK_AVAILABLE

# Настраиваем логирование через глобальную конфигурацию
logger = logging.getLogger(__name__)

from voice_control.recognizers.base_recognizer import BaseRecognizer
from voice_control.recognizers.openai_recognizer import OpenAISpeechRecognizer
from voice_control.recognizers.yandex_recognizer import YandexSpeechRecognizer
from voice_control.recognizers.vosk_recognizer import VoskSpeechRecognizer
from voice_control.recognizer_loader.google_loader import create_google_recognizer
from voice_control.ui.settings_tabs.openai_settings_tab import OpenAISettingsTab
from voice_control.ui.settings_tabs.google_settings_tab import GoogleSettingsTab
from voice_control.ui.settings_tabs.yandex_settings_tab import YandexSettingsTab
from voice_control.ui.settings_tabs.vosk_settings_tab import VoskSettingsTab
from settings_modules.settings_manager import SettingsManager

if TYPE_CHECKING:
    from settings_modules.settings_manager import SettingsManager


class SettingsTabRecognizer(QWidget):
    """Вкладка настроек для распознавания речи."""

    settings_applied = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.settings_manager: "SettingsManager" = SettingsManager.instance()
        self.recognizer: Optional[BaseRecognizer] = None
        self.settings_widgets: Dict[str, QWidget] = {}
        self.init_ui()
        self.load_settings()

    def showEvent(self, event):
        super().showEvent(event)
        self._notify_settings_widget_activated()

    def retranslate_ui(self):
        self.recognizer_type_group.setTitle(self.tr("Тип распознавателя"))
        self.recognizer_type_combo.setItemText(0, self.tr("Yandex SpeechKit"))
        if VOSK_AVAILABLE:
            self.recognizer_type_combo.setItemText(
                self.recognizer_type_combo.findData("vosk"), self.tr("Локальный (Vosk)")
            )
        self.recognizer_type_combo.setItemText(
            self.recognizer_type_combo.findData("google"),
            self.tr("Google Cloud Speech-to-Text"),
        )
        self.recognizer_type_combo.setItemText(
            self.recognizer_type_combo.findData("openai"),
            self.tr("OpenAI Speech / Whisper"),
        )
        # Вкладка монетизации удалена

        self.apply_button.setText(self.tr("Применить и сохранить настройки"))

        # Retranslate child tabs
        for widget in self.settings_widgets.values():
            if hasattr(widget, "retranslate_ui"):
                widget.retranslate_ui()

    def init_ui(self):
        layout = QVBoxLayout(self)

        self.recognizer_type_group = QGroupBox()
        recognizer_type_layout = QHBoxLayout(self.recognizer_type_group)
        self.recognizer_type_combo = QComboBox()
        self.recognizer_type_combo.addItem(
            "", "yandex"
        )  # Text will be set in retranslate_ui
        if VOSK_AVAILABLE:
            self.recognizer_type_combo.addItem(
                "", "vosk"
            )  # Text will be set in retranslate_ui
        self.recognizer_type_combo.addItem(
            "", "openai"
        )  # Text will be set in retranslate_ui
        self.recognizer_type_combo.addItem(
            "", "google"
        )  # Text will be set in retranslate_ui
        # Вкладка монетизации удалена
        recognizer_type_layout.addWidget(self.recognizer_type_combo)
        layout.addWidget(self.recognizer_type_group)

        self.stacked_widget = QStackedWidget()
        layout.addWidget(self.stacked_widget)
        self.settings_pages: Dict[str, QWidget] = {}

        # Создаем и добавляем вкладки настроек
        self.yandex_settings_tab = YandexSettingsTab()
        yandex_scroll = QScrollArea()
        yandex_scroll.setWidget(self.yandex_settings_tab)
        yandex_scroll.setWidgetResizable(True)
        yandex_scroll.setFrameShape(QFrame.NoFrame)
        yandex_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        yandex_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.stacked_widget.addWidget(yandex_scroll)
        self.settings_widgets["yandex"] = self.yandex_settings_tab
        self.settings_pages["yandex"] = yandex_scroll

        if VOSK_AVAILABLE:
            self.vosk_settings_tab = VoskSettingsTab()
            vosk_scroll = QScrollArea()
            vosk_scroll.setWidget(self.vosk_settings_tab)
            vosk_scroll.setWidgetResizable(True)
            vosk_scroll.setFrameShape(QFrame.NoFrame)
            vosk_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
            vosk_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
            self.stacked_widget.addWidget(vosk_scroll)
            self.settings_widgets["vosk"] = self.vosk_settings_tab
            self.settings_pages["vosk"] = vosk_scroll

        self.google_settings_tab = GoogleSettingsTab()
        google_scroll = QScrollArea()
        google_scroll.setWidget(self.google_settings_tab)
        google_scroll.setWidgetResizable(True)
        google_scroll.setFrameShape(QFrame.NoFrame)
        google_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        google_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.stacked_widget.addWidget(google_scroll)
        self.settings_widgets["google"] = self.google_settings_tab
        self.settings_pages["google"] = google_scroll
        self.openai_settings_tab = OpenAISettingsTab()
        openai_scroll = QScrollArea()
        openai_scroll.setWidget(self.openai_settings_tab)
        openai_scroll.setWidgetResizable(True)
        openai_scroll.setFrameShape(QFrame.NoFrame)
        openai_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        openai_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.stacked_widget.addWidget(openai_scroll)
        self.settings_widgets["openai"] = self.openai_settings_tab
        self.settings_pages["openai"] = openai_scroll

        # Вкладка монетизации удалена - покупки осуществляются через веб-интерфейс

        self.recognizer_type_combo.currentTextChanged.connect(
            self.on_recognizer_type_changed
        )

        self.apply_button = QPushButton()
        self.apply_button.clicked.connect(self.apply_settings)
        layout.addWidget(self.apply_button)

        layout.addStretch()

        self.retranslate_ui()

    def on_recognizer_type_changed(self, recognizer_id_text: Optional[str] = None):
        # Если recognizer_id_text не передан (например, при первом вызове из init_ui до connect)
        # или если currentData() возвращает None (хотя не должно для QComboBox с элементами)
        # берем текущее значение из комбобокса.
        current_id = self.recognizer_type_combo.currentData()
        if not current_id:
            logger.warning(
                "recognizer_type_combo.currentData() вернул None или пустую строку."
            )
            # Можно установить значение по умолчанию, если это необходимо
            # current_id = "yandex" # Например
            # self.recognizer_type_combo.setCurrentIndex(self.recognizer_type_combo.findData(current_id))
            return  # ли просто выйти, если нет данных для обработки

        logger.debug(f"Смена типа распознавателя на: {current_id}")
        if current_id in self.settings_pages:
            self.stacked_widget.setCurrentWidget(self.settings_pages[current_id])
            if self.isVisible():
                self._notify_settings_widget_activated(current_id)
        else:
            logger.warning(f"Виджет настроек для '{current_id}' не найден.")
            # Можно скрыть QStackedWidget или показать пустую страницу
            # self.stacked_widget.setCurrentIndex(-1) # или какой-то индекс по умолчанию
    def _notify_settings_widget_activated(
        self, recognizer_type: Optional[str] = None
    ) -> None:
        current_id = str(
            recognizer_type or self.recognizer_type_combo.currentData() or ""
        ).strip()
        if not current_id:
            return
        widget = self.settings_widgets.get(current_id)
        refresh_hook = getattr(widget, "refresh_on_open", None)
        if callable(refresh_hook):
            try:
                refresh_hook()
            except Exception as exc:
                logger.debug(
                    "Не удалось обновить данные при открытии страницы настроек '%s'",
                    current_id,
                    exc_info=exc,
                )

    def apply_settings(self):
        recognizer_type = self.recognizer_type_combo.currentData()
        current_settings_widget = self.settings_widgets.get(recognizer_type)

        if not current_settings_widget:
            QMessageBox.warning(
                self,
                self.tr("Ошибка"),
                self.tr("Не найден виджет настроек для {}").format(recognizer_type),
            )
            return

        if not hasattr(current_settings_widget, "is_valid") or not hasattr(
            current_settings_widget, "get_settings"
        ):
            QMessageBox.warning(
                self,
                self.tr("Ошибка"),
                self.tr(
                    "Виджет настроек для {} не реализует необходимые методы."
                ).format(recognizer_type),
            )
            return

        if not current_settings_widget.is_valid():
            # Сообщение об ошибке должно отображаться внутри is_valid()
            return

        config = current_settings_widget.get_settings()
        logger.info(
            f"Применение настроек для {recognizer_type} с конфигурацией: {config}"
        )

        try:
            if recognizer_type == "yandex":
                self.recognizer = YandexSpeechRecognizer(config=config)
            elif recognizer_type == "vosk" and VOSK_AVAILABLE:
                # Не пересоздаём распознаватель, если настройки не изменились
                if (
                    self.recognizer is not None
                    and isinstance(self.recognizer, VoskSpeechRecognizer)
                    and hasattr(self.recognizer, "config")
                ):
                    old_config = self.recognizer.config
                    if (
                        old_config.get("model_path") == config.get("model_path")
                        and old_config.get("mode") == config.get("mode")
                        and old_config.get("sample_rate") == config.get("sample_rate")
                    ):
                        # Настройки не изменились — только сохраняем, не загружаем модель заново
                        logger.info(
                            "Vosk настройки не изменились, модель не перезагружается."
                        )
                        self.save_settings()
                        QMessageBox.information(
                            self, self.tr("Успех"), self.tr("Настройки сохранены.")
                        )
                        return
                self.recognizer = VoskSpeechRecognizer(config=config)
            elif recognizer_type == "google":
                self.recognizer = create_google_recognizer(config)
            elif recognizer_type == "openai":
                self.recognizer = OpenAISpeechRecognizer(config=config)
            else:
                QMessageBox.warning(
                    self,
                    self.tr("Ошибка"),
                    self.tr("Неизвестный тип распознавателя: {}").format(
                        recognizer_type
                    ),
                )
                return

            self.settings_applied.emit(self.recognizer)
            self.save_settings()  # Сохраняем настройки после успешного применения
            QMessageBox.information(
                self,
                self.tr("Успех"),
                self.tr("Настройки успешно применены и сохранены."),
            )
            logger.info(f"Настройки для {recognizer_type} успешно применены.")

        except Exception as e:
            logger.error(
                f"Ошибка при создании или применении распознавателя {recognizer_type}: {e}"
            )
            if recognizer_type == "vosk":
                try:
                    box = QMessageBox(self)
                    box.setIcon(QMessageBox.Warning)
                    box.setWindowTitle(self.tr("Настройка Vosk"))
                    box.setText(
                        self.tr(
                            "Модель Vosk не найдена или не указана. Укажите путь к модели или скачайте подходящую."
                        )
                    )
                    open_btn = box.addButton(
                        self.tr("Открыть настройки Vosk"), QMessageBox.AcceptRole
                    )
                    cancel_btn = box.addButton(
                        self.tr("Отмена"), QMessageBox.RejectRole
                    )
                    box.exec()
                    if box.clickedButton() == open_btn:
                        idx = self.recognizer_type_combo.findData("vosk")
                        if idx != -1:
                            self.recognizer_type_combo.setCurrentIndex(idx)
                        page = self.settings_pages.get("vosk")
                        if page:
                            self.stacked_widget.setCurrentWidget(page)
                except Exception:
                    pass
            elif recognizer_type == "google":
                try:
                    box = QMessageBox(self)
                    box.setIcon(QMessageBox.Warning)
                    box.setWindowTitle(self.tr("Настройка Google"))
                    box.setText(
                        self.tr(
                            "Креденшелы Google не указаны или недействительны. Укажите путь к JSON credentials и параметры."
                        )
                    )
                    open_btn = box.addButton(
                        self.tr("Открыть настройки Google"), QMessageBox.AcceptRole
                    )
                    cancel_btn = box.addButton(
                        self.tr("Отмена"), QMessageBox.RejectRole
                    )
                    box.exec()
                    if box.clickedButton() == open_btn:
                        idx = self.recognizer_type_combo.findData("google")
                        if idx != -1:
                            self.recognizer_type_combo.setCurrentIndex(idx)
                        page = self.settings_pages.get("google")
                        if page:
                            self.stacked_widget.setCurrentWidget(page)
                except Exception:
                    pass
            elif recognizer_type == "openai":
                try:
                    box = QMessageBox(self)
                    box.setIcon(QMessageBox.Warning)
                    box.setWindowTitle(self.tr("OpenAI Speech"))
                    box.setText(
                        self.tr(
                            "OpenAI Speech РЅРµ РЅР°СЃС‚СЂРѕРµРЅ. РџСЂРѕРІРµСЂСЊС‚Рµ voice key РёР»Рё РѕР±С‰РёР№ OPENAI_API_KEY, "
                            "Р° С‚Р°РєР¶Рµ РґРѕСЃС‚СѓРїРЅРѕСЃС‚СЊ speech-РјРѕРґРµР»РµР№."
                        )
                    )
                    open_btn = box.addButton(
                        self.tr("РћС‚РєСЂС‹С‚СЊ РЅР°СЃС‚СЂРѕР№РєРё OpenAI"),
                        QMessageBox.AcceptRole,
                    )
                    box.addButton(self.tr("РћС‚РјРµРЅР°"), QMessageBox.RejectRole)
                    box.exec()
                    if box.clickedButton() == open_btn:
                        idx = self.recognizer_type_combo.findData("openai")
                        if idx != -1:
                            self.recognizer_type_combo.setCurrentIndex(idx)
                        page = self.settings_pages.get("openai")
                        if page:
                            self.stacked_widget.setCurrentWidget(page)
                except Exception:
                    pass
            else:
                QMessageBox.critical(
                    self,
                    self.tr("Ошибка применения настроек"),
                    self.tr("Не удалось применить настройки для {}:\n{}").format(
                        recognizer_type, e
                    ),
                )

    def save_settings(self):
        """Сохранение настроек с использованием SettingsManager."""
        current_recognizer_type = self.recognizer_type_combo.currentData()
        self.settings_manager.set_setting(
            "voice_recognition.recognizer_type", current_recognizer_type
        )

        active_widget = self.settings_widgets.get(current_recognizer_type)
        if active_widget and hasattr(active_widget, "save_specific_settings"):
            # Поддерживаем обе сигнатуры: с менеджером настроек и без аргументов
            try:
                active_widget.save_specific_settings(self.settings_manager)
            except TypeError:
                active_widget.save_specific_settings()
            logger.info(
                f"Специфичные настройки для типа '{current_recognizer_type}' сохранены через его собственный метод."
            )
        elif active_widget and hasattr(active_widget, "get_settings"):
            # Fallback для виджетов без save_specific_settings
            specific_settings = active_widget.get_settings()
            self.settings_manager.update_settings(
                {"voice_recognition": {current_recognizer_type: specific_settings}}
            )
            logger.info(
                f"Специфичные настройки для типа '{current_recognizer_type}' сохранены через SettingsManager (fallback)."
            )
        else:
            logger.warning(
                f"Виджет для '{current_recognizer_type}' не имеет методов для сохранения настроек."
            )

        logger.info(
            f"Общие настройки сохранены. Текущий тип распознавателя: '{current_recognizer_type}'."
        )

    def load_settings(self):
        """Загрузка настроек с использованием SettingsManager."""
        recognizer_type = self.settings_manager.get_setting(
            "voice_recognition.recognizer_type", "vosk"
        )
        if recognizer_type == "google_web":
            try:
                QMessageBox.information(
                    self,
                    self.tr("Google Web больше не поддерживается"),
                    self.tr(
                        "Google Web распознавание устарело и отключено. "
                        "Мы переключили вас на Google Cloud."
                    ),
                )
            except Exception:
                pass
            recognizer_type = "google"
            self.settings_manager.set_setting(
                "voice_recognition.recognizer_type", recognizer_type
            )

        index = self.recognizer_type_combo.findData(recognizer_type)
        if index != -1:
            self.recognizer_type_combo.setCurrentIndex(index)
        elif self.recognizer_type_combo.count() > 0:
            self.recognizer_type_combo.setCurrentIndex(0)
            recognizer_type = self.recognizer_type_combo.currentData()
            logger.warning(
                f"Сохраненный тип распознавателя '{recognizer_type}' не найден. Установлен первый доступный: '{recognizer_type}'."
            )
        else:
            logger.warning(
                "Нет доступных типов распознавателей. Загрузка настроек невозможна."
            )
            return

        for r_type, widget in self.settings_widgets.items():
            if hasattr(widget, "load_specific_settings"):
                try:
                    widget.load_specific_settings(self.settings_manager)
                    logger.info(
                        f"Специфичные настройки для '{r_type}' загружены виджетом."
                    )
                except Exception as e:
                    logger.error(
                        f"Ошибка при загрузке специфичных настроек для '{r_type}': {e}",
                        exc_info=True,
                    )
            elif hasattr(widget, "set_settings"):  # Fallback
                settings = self.settings_manager.get_setting(
                    f"voice_recognition.{r_type}", {}
                )
                widget.set_settings(settings)
                logger.info(f"Настройки для '{r_type}' загружены в виджет (fallback).")
            else:
                logger.warning(
                    f"Виджет для '{r_type}' не имеет метода для загрузки настроек."
                )

        logger.info(
            f"Настройки загружены. Активный тип распознавателя: '{self.recognizer_type_combo.currentData()}'."
        )

    def get_recognizer(self) -> Optional[BaseRecognizer]:
        """
        Получение текущего экземпляра распознавателя речи.
        Экземпляр создается или обновляется при вызове apply_settings.

        Returns:
            Распознаватель речи (экземпляр BaseRecognizer или его наследника)
            или None, если он не был успешно инициализирован.
        """
        return self.recognizer
