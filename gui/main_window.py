"""
Главное окно приложения Screph
"""

import os
import sys
import logging
import time
from PySide6.QtWidgets import (
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QTabWidget,
    QPushButton,
    QLabel,
    QMessageBox,
    QApplication,
    QFileDialog,
    QSystemTrayIcon,
    QMenu,
    QStatusBar,
    QComboBox,
    QListWidget,
    QListWidgetItem,
    QStackedWidget,
    QSplitter,
    QSizePolicy,
    QFrame,
)
from PySide6.QtCore import Qt, QSize, Signal, QObject, QTranslator, QLocale, QEvent
from PySide6.QtGui import QIcon, QAction, QFont

# Импортируем компоненты GUI
from gui.assets import load_icon
from gui.search import SettingsSearchWidget
from gui.settings_tab import SettingsTab
from gui.ide_interaction_tab import IdeInteractionTab
from optional_features.registry import get_optional_feature_registry

try:
    from gui.docs import DocumentationTab

    _DOCS_AVAILABLE = True
except ImportError:
    DocumentationTab = None
    _DOCS_AVAILABLE = False

from gui.tray_app_tab import TrayAppTab
from voice_control.ui.settings_tab import SettingsTabRecognizer
from voice_control.ui.recognition_tab import RecognitionTab
from gui.yolo_models_tab import YoloModelsTab
from gui.llm_settings_tab import LLMSettingsTab
from gui.cv_settings_tab import CVSettingsTab
from gui.logging_settings_tab import LoggingSettingsTab
# Импортируем вкладки для SelectorSettingsWidget
from settings_modules.tabs.file_settings_tab import FileSettingsTab
from settings_modules.tabs.selection_settings_tab import SelectionSettingsTab
from settings_modules.tabs.ui_settings_tab import UISettingsTab

# Импортируем конфигурацию
from translation_manager import get_translation_manager

# Удаляем импорт auth_callback_server - теперь он в ModernAuthManager, open_login_in_browser
from settings_modules.settings_manager import SettingsManager

# Настройка логирования
logger = logging.getLogger(__name__)
_MONETIZATION_UNAVAILABLE_LOGGED = False
_ACCOUNT_UNAVAILABLE_LOGGED = False


def _log_account_unavailable_once(reason: str = "") -> None:
    global _ACCOUNT_UNAVAILABLE_LOGGED
    if _ACCOUNT_UNAVAILABLE_LOGGED:
        return
    _ACCOUNT_UNAVAILABLE_LOGGED = True
    text = "Account UI components not available"
    details = str(reason or "").strip()
    if details:
        logger.info("%s: %s", text, details)
    else:
        logger.info(text)


def _log_monetization_unavailable_once(reason: str = "") -> None:
    global _MONETIZATION_UNAVAILABLE_LOGGED
    if _MONETIZATION_UNAVAILABLE_LOGGED:
        return
    _MONETIZATION_UNAVAILABLE_LOGGED = True
    text = "Monetization components not available"
    details = str(reason or "").strip()
    if details:
        logger.warning("%s: %s", text, details)
    else:
        logger.warning(text)


class SelectorSettingsWidget(QWidget):
    """Виджет настроек выбора элементов, содержащий вкладки"""

    def __init__(self, settings_manager, parent=None):
        super().__init__(parent)
        self.settings_manager = settings_manager
        self.setup_ui()

    def setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.tab_widget = QTabWidget()
        layout.addWidget(self.tab_widget)

        # Инициализация вкладок
        self.selection_tab = SelectionSettingsTab(self.settings_manager)
        self.ui_tab = UISettingsTab(self.settings_manager)  # Включает настройки лупы
        self.files_tab = FileSettingsTab(self.settings_manager)

        # Добавление вкладок
        self.tab_widget.addTab(self.selection_tab, self.tr("Выделение"))
        self.tab_widget.addTab(self.ui_tab, self.tr("Интерфейс"))
        self.tab_widget.addTab(self.files_tab, self.tr("Файлы и форматы"))

    def retranslate_ui(self):
        """Обновление переводов"""
        self.tab_widget.setTabText(0, self.tr("Выделение"))
        self.tab_widget.setTabText(1, self.tr("Интерфейс"))
        self.tab_widget.setTabText(2, self.tr("Файлы и форматы"))

        # Обновление переводов внутри вкладок
        if hasattr(self.selection_tab, "retranslate_ui"):
            self.selection_tab.retranslate_ui()
        if hasattr(self.ui_tab, "retranslate_ui"):
            self.ui_tab.retranslate_ui()
        if hasattr(self.files_tab, "retranslate_ui"):
            self.files_tab.retranslate_ui()


class MainWindow(QMainWindow):
    """Главное окно приложения Screph"""

    def __init__(self):
        super().__init__()

        self.settings_manager = SettingsManager.instance()
        self.translation_manager = get_translation_manager(self.settings_manager)
        self.optional_features = get_optional_feature_registry()

        account_binding = self.optional_features.account_widget
        if not account_binding.available:
            _log_account_unavailable_once(account_binding.reason)
        self.account_widget = account_binding.cls(self)
        self.auth_manager = getattr(self.account_widget, "auth_manager", None)
        self.setWindowTitle(self.tr("Screph — Настройки"))
        self.setMinimumSize(900, 650)

        # Инициализация компонентов монетизации
        self.monetization_service = None
        self.balance_widget = None
        self.monetization_integration = None
        # Троттлинг повторной инициализации монетизации
        self._mon_last_setup_time = 0.0
        self._mon_last_account_status = None

        # Инициализация UI
        self.setup_ui()

        # Инициализация монетизации
        self.setup_monetization()

        # Загрузка конфигурации
        self.load_config()

        # Подключение сигналов
        self.connect_signals()

        # Подключаем сигналы от account_widget для переинициализации монетизации
        if hasattr(self, "account_widget") and hasattr(
            self.account_widget, "account_changed"
        ):
            self.account_widget.account_changed.connect(self.on_account_changed)

        logger.info("Главное окно инициализировано")

    def retranslate_ui(self):
        """Обновление переводов интерфейса"""
        try:
            # Обновляем заголовок окна
            self.setWindowTitle(self.tr("Screph — Настройки"))

            # Обновляем статусную строку
            if hasattr(self, "status_bar"):
                self.status_bar.showMessage(self.tr("Готово"))

            # Обновляем названия пунктов боковой навигации
            if hasattr(self, "_nav_items"):
                nav_labels = self._get_nav_labels()
                for i, (label, _icon) in enumerate(nav_labels):
                    if i < self.nav_list.count():
                        item = self.nav_list.item(i)
                        if item:
                            item.setText(label)

            # Обновляем переводы во вкладках
            if hasattr(self.settings_tab, "retranslate_ui"):
                self.settings_tab.retranslate_ui()
            if hasattr(self.ide_interaction_tab, "retranslate_ui"):
                self.ide_interaction_tab.retranslate_ui()
            if hasattr(self.tray_app_tab, "retranslate_ui"):
                self.tray_app_tab.retranslate_ui()
            # Вложенные вкладки распознавания речи
            if hasattr(self, "voice_recognition_tab") and isinstance(
                self.voice_recognition_tab, QTabWidget
            ):
                self.voice_recognition_tab.setTabText(0, self.tr("Настройки"))
                self.voice_recognition_tab.setTabText(1, self.tr("Тест распознавания"))
            if hasattr(self, "voice_recognition_settings") and hasattr(
                self.voice_recognition_settings, "retranslate_ui"
            ):
                self.voice_recognition_settings.retranslate_ui()
            if hasattr(self, "voice_recognition_test") and hasattr(
                self.voice_recognition_test, "retranslate_ui"
            ):
                self.voice_recognition_test.retranslate_ui()
            if hasattr(self.yolo_models_tab, "retranslate_ui"):
                self.yolo_models_tab.retranslate_ui()
            if hasattr(self, "llm_settings_tab") and hasattr(
                self.llm_settings_tab, "retranslate_ui"
            ):
                self.llm_settings_tab.retranslate_ui()
            if hasattr(self, "cv_settings_tab") and hasattr(
                self.cv_settings_tab, "retranslate_ui"
            ):
                self.cv_settings_tab.retranslate_ui()
            if hasattr(self.selector_settings_widget, "retranslate_ui"):
                self.selector_settings_widget.retranslate_ui()
            if hasattr(self, "logging_settings_tab") and hasattr(
                self.logging_settings_tab, "retranslate_ui"
            ):
                self.logging_settings_tab.retranslate_ui()
            if hasattr(self, "documentation_tab") and hasattr(
                self.documentation_tab, "retranslate_ui"
            ):
                self.documentation_tab.retranslate_ui()

            logger.info("Main window UI retranslated")

        except Exception as e:
            logger.error(f"Error retranslating main window UI: {e}")

    def changeEvent(self, event):
        """Обработчик события смены языка"""
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    # ── Навигация: определение структуры категорий ──────────────────────

    def _get_nav_labels(self):
        """Возвращает список (label, icon_filename_or_empty) для навигации.

        Заголовки категорий имеют пустую строку icon.
        """
        base_nav_labels = [
            # ── Общие ──
            (self.tr("ОБЩИЕ"), ""),
            (self.tr("Аккаунт"), "nav_account.png"),
            (self.tr("Общие настройки"), "nav_settings.png"),
            (self.tr("Настройки трея"), "nav_tray.png"),
            # ── AI / Модели ──
            (self.tr("AI / МОДЕЛИ"), ""),
            (self.tr("Настройки LLM"), "nav_llm.png"),
            (self.tr("Настройки CV"), "nav_cv.png"),
            (self.tr("Модели YOLO"), "nav_yolo.png"),
            (self.tr("Выбор элементов"), "nav_selector.png"),
            # ── Автоматизация ──
            (self.tr("АВТОМАТИЗАЦИЯ"), ""),
            (self.tr("Взаимодействие с IDE"), "nav_ide.png"),
            (self.tr("Распознавание речи"), "nav_voice.png"),
            # ── Разработчику ──
            (self.tr("РАЗРАБОТЧИКУ"), ""),
            (self.tr("Логирование"), "nav_logging.png"),
        ]
        docs_nav_labels = []
        if _DOCS_AVAILABLE:
            docs_nav_labels = [
                (self.tr("\u0421\u041f\u0420\u0410\u0412\u041a\u0410"), ""),
                (self.tr("\u0414\u043e\u043a\u0443\u043c\u0435\u043d\u0442\u0430\u0446\u0438\u044f"), "nav_docs.png"),
            ]
        return base_nav_labels + docs_nav_labels


    # ── setup_ui ───────────────────────────────────────────────────────

    def setup_ui(self):
        """Настройка интерфейса с боковой навигацией"""
        # Создаем центральный виджет
        central_widget = QWidget()
        self.setCentralWidget(central_widget)

        # Основной компоновщик
        main_layout = QVBoxLayout(central_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # ── Сплиттер: навигация | содержимое ──
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)

        # ── Левая панель — навигация ──
        nav_container = QWidget()
        nav_layout = QVBoxLayout(nav_container)
        nav_layout.setContentsMargins(0, 0, 0, 0)
        nav_layout.setSpacing(0)

        # Поле поиска по настройкам
        self.search_widget = SettingsSearchWidget()
        self.search_widget.navigate_to_page.connect(self._select_page_index)
        nav_layout.addWidget(self.search_widget)

        self.nav_list = QListWidget()
        self.nav_list.setFrameShape(QFrame.Shape.NoFrame)
        self.nav_list.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.nav_list.setSpacing(0)
        nav_layout.addWidget(self.nav_list)
        nav_container.setMinimumWidth(180)
        nav_container.setMaximumWidth(260)

        # ── Правая панель — содержимое ──
        self.pages = QStackedWidget()

        self.splitter.addWidget(nav_container)
        self.splitter.addWidget(self.pages)
        self.splitter.setStretchFactor(0, 0)  # навигация — фикс
        self.splitter.setStretchFactor(1, 1)  # содержимое — растягивается
        self.splitter.setSizes([210, 690])

        main_layout.addWidget(self.splitter)

        # ── Создаём виджеты вкладок ──
        self.settings_tab = SettingsTab()
        self.ide_interaction_tab = IdeInteractionTab()
        self.tray_app_tab = TrayAppTab()
        self.voice_recognition_tab = QTabWidget()  # Вложенные вкладки
        self.voice_recognition_settings = SettingsTabRecognizer()
        self.voice_recognition_test = RecognitionTab(self.settings_manager)
        self.voice_recognition_tab.addTab(
            self.voice_recognition_settings, self.tr("Настройки")
        )
        self.voice_recognition_tab.addTab(
            self.voice_recognition_test, self.tr("Тест распознавания")
        )
        self.yolo_models_tab = YoloModelsTab()
        self.selector_settings_widget = SelectorSettingsWidget(self.settings_manager)
        self.llm_settings_tab = LLMSettingsTab()
        self.cv_settings_tab = CVSettingsTab()
        self.logging_settings_tab = LoggingSettingsTab()
        self.documentation_tab = (
            DocumentationTab() if _DOCS_AVAILABLE and DocumentationTab else None
        )

        # Порядок виджетов должен совпадать с порядком selectable-элементов
        # в навигации (пропуская заголовки категорий).
        self._page_widgets = [
            self.account_widget,           # Аккаунт
            self.settings_tab,             # Общие настройки
            self.tray_app_tab,             # Настройки трея
            self.llm_settings_tab,         # Настройки LLM
            self.cv_settings_tab,          # Настройки CV
            self.yolo_models_tab,          # Модели YOLO
            self.selector_settings_widget, # Выбор элементов
            self.ide_interaction_tab,       # Взаимодействие с IDE
            self.voice_recognition_tab,    # Распознавание речи
            self.logging_settings_tab,     # Логирование
        ]

        if self.documentation_tab is not None:
            self._page_widgets.append(self.documentation_tab)

        for w in self._page_widgets:
            self.pages.addWidget(w)

        # ── Заполняем боковую навигацию ──
        self._nav_items = []  # (item, page_index_or_None)
        nav_labels = self._get_nav_labels()
        page_idx = 0

        self.nav_list.setIconSize(QSize(24, 24))

        for label, icon_file in nav_labels:
            item = QListWidgetItem()
            if not icon_file:
                # Это заголовок категории — не кликабельный
                item.setText(label)
                item.setFlags(Qt.ItemFlag.NoItemFlags)
                header_font = QFont()
                header_font.setPointSize(8)
                header_font.setBold(True)
                item.setFont(header_font)
                item.setSizeHint(QSize(0, 32))
                self._nav_items.append((item, None))
            else:
                # Обычный пункт навигации с иконкой
                icon = load_icon(icon_file)
                if not icon.isNull():
                    item.setIcon(icon)
                item.setText(label)
                item.setSizeHint(QSize(0, 36))
                self._nav_items.append((item, page_idx))
                page_idx += 1
            self.nav_list.addItem(item)

        # Соединяем выбор в навигации с переключением страниц
        self.nav_list.currentRowChanged.connect(self._on_nav_row_changed)

        # Восстанавливаем последнюю выбранную вкладку
        saved_page = self.settings_manager.get_setting(
            "ui.last_settings_page", 0, expected_type=int
        )
        self._select_page_index(saved_page)

        # ── Статусная строка ──
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.status_bar.showMessage(self.tr("Готово"))

        # Создаём save_button как скрытый (для обратной совместимости с connect_signals)
        self.save_button = QPushButton(self.tr("Сохранить настройки"))
        self.save_button.setVisible(False)

        # ── Стилизация боковой панели ──
        self._apply_nav_stylesheet()

    def _apply_nav_stylesheet(self):
        """Стилизация боковой навигации."""
        self.nav_list.setStyleSheet(
            """
            QListWidget {
                background: transparent;
                border: none;
                outline: none;
                padding-top: 6px;
            }
            QListWidget::item {
                padding: 6px 14px;
                border-radius: 6px;
                margin: 1px 6px;
                color: palette(text);
            }
            QListWidget::item:selected {
                background-color: palette(highlight);
                color: palette(highlighted-text);
            }
            QListWidget::item:hover:!selected {
                background-color: rgba(128, 128, 128, 40);
            }
            QListWidget::item:disabled {
                background: transparent;
                padding: 10px 14px 2px 14px;
                color: palette(dark);
            }
            """
        )

    def _on_nav_row_changed(self, row: int):
        """Обработка переключения пункта навигации."""
        if row < 0 or row >= len(self._nav_items):
            return
        _item, page_idx = self._nav_items[row]
        if page_idx is None:
            # Нажали на заголовок категории — выбрать следующий selectable
            for next_row in range(row + 1, len(self._nav_items)):
                _, next_page = self._nav_items[next_row]
                if next_page is not None:
                    self.nav_list.setCurrentRow(next_row)
                    return
            return
        self.pages.setCurrentIndex(page_idx)
        # Сохраняем последнюю открытую вкладку
        try:
            self.settings_manager.set_setting("ui.last_settings_page", page_idx)
        except Exception:
            pass

    def _select_page_index(self, page_idx: int):
        """Выбрать страницу по индексу виджета."""
        page_idx = max(0, min(page_idx, len(self._page_widgets) - 1))
        for row, (_item, pi) in enumerate(self._nav_items):
            if pi == page_idx:
                self.nav_list.setCurrentRow(row)
                self.pages.setCurrentIndex(page_idx)
                return
        # Fallback: выбрать первый selectable
        for row, (_item, pi) in enumerate(self._nav_items):
            if pi is not None:
                self.nav_list.setCurrentRow(row)
                self.pages.setCurrentIndex(pi)
                return

    def setup_monetization(self):
        """Простая инициализация системы монетизации"""
        # logger.debug("=== SETTING UP MONETIZATION ===")
        self.monetization_service = None
        self.monetization_integration = None

        monetization_binding = self.optional_features.monetization_service
        if not monetization_binding.available:
            _log_monetization_unavailable_once(monetization_binding.reason)
            return

        try:
            # Получаем токен пользователя
            user_token = None
            if hasattr(self, "account_widget") and hasattr(
                self.account_widget, "auth_manager"
            ):
                user_token = self.account_widget.auth_manager.get_access_token()

            # Создаем сервис монетизации только если есть токен
            if user_token:
                # logger.debug("Creating MonetizationService...")
                self.monetization_service = monetization_binding.cls(
                    user_token=user_token
                )
                # logger.debug("✅ MonetizationService initialized")

                # Обновляем BalanceWidget в status bar
                if hasattr(self, "balance_widget") and self.balance_widget:
                    current_balance = self.monetization_service.get_current_balance()
                    # logger.debug(f"🎯 Updating status bar BalanceWidget: {current_balance} minutes")
                    self.balance_widget.update_balance(current_balance)
            else:
                logger.debug("No user token available, monetization not initialized")

        except Exception as e:
            logger.warning(f"❌ Error setting up monetization: {e}")
            import traceback

            logger.debug(f"Traceback: {traceback.format_exc()}")

    def connect_signals(self):
        """Подключение сигналов к обработчикам"""
        # Кнопка «Сохранить» скрыта, но подключаем для обратной совместимости
        self.save_button.clicked.connect(self.save_config)

        # Подключаем сигнал сохранения от элемент селектора к IDE
        if hasattr(self.ide_interaction_tab, "connect_element_selector_signal"):
            self.ide_interaction_tab.connect_element_selector_signal()

        if hasattr(self.llm_settings_tab, "settings_changed") and hasattr(
            self.cv_settings_tab, "refresh_from_external_settings"
        ):
            self.llm_settings_tab.settings_changed.connect(
                self.cv_settings_tab.refresh_from_external_settings
            )
        if hasattr(self.cv_settings_tab, "settings_changed") and hasattr(
            self.llm_settings_tab, "refresh_from_external_config"
        ):
            self.cv_settings_tab.settings_changed.connect(
                self.llm_settings_tab.refresh_from_external_config
            )

        # Подключаем сигналы виджета баланса
        if self.balance_widget:
            self.balance_widget.purchase_requested.connect(self.show_purchase_dialog)
            self.balance_widget.low_balance_warning.connect(
                self.handle_low_balance_warning
            )

    def load_config(self):
        """Загрузка настроек"""
        try:
            self.settings_manager.reload_if_changed()
            self.settings_tab.load_config({})
            self.ide_interaction_tab.load_config({})
            self.tray_app_tab.load_config({})
            self.yolo_models_tab.load_config({})
            if hasattr(self, "logging_settings_tab"):
                self.logging_settings_tab.load_config({})
            self.status_bar.showMessage(self.tr("Настройки загружены"))
            logger.info("Настройки загружены")
        except Exception as e:
            self.status_bar.showMessage(
                self.tr("Ошибка при загрузке настроек: {}").format(str(e))
            )
            logger.error(f"Ошибка при загрузке настроек: {str(e)}", exc_info=True)

    def save_config(self):
        """Сохранение настроек"""
        try:
            self.settings_tab.get_config()
            self.ide_interaction_tab.get_config()
            self.tray_app_tab.get_config()
            self.yolo_models_tab.get_config()
            if hasattr(self, "logging_settings_tab"):
                self.logging_settings_tab.get_config()

            # Сохраняем настройки LLM (через их собственный механизм)
            if hasattr(self, "llm_settings_tab") and hasattr(
                self.llm_settings_tab, "save_settings"
            ):
                self.llm_settings_tab.save_settings()
            if not self.settings_manager.save_settings():
                self.status_bar.showMessage(
                    self.tr("Не удалось запланировать сохранение настроек")
                )
                logger.error("Не удалось запланировать сохранение настроек")
                return False
            self.settings_manager.flush_pending_save()
            if self.settings_manager.is_dirty():
                self.status_bar.showMessage(
                    self.tr("Не удалось сохранить настройки")
                )
                logger.error("Настройки остались dirty после flush_pending_save")
                return False
            self.status_bar.showMessage(self.tr("Настройки сохранены"))
            logger.info("Настройки сохранены")
        except Exception as e:
            self.status_bar.showMessage(
                self.tr("Ошибка при сохранении настроек: {}").format(str(e))
            )
            logger.error(f"Ошибка при сохранении настроек: {str(e)}", exc_info=True)

    # Методы для обработки событий монетизации
    def on_balance_changed(self, new_balance: int):
        """Обработка изменения баланса"""
        logger.info(f"Balance changed to: {new_balance}")
        self.status_bar.showMessage(
            self.tr("Баланс: {} минут").format(new_balance), 3000
        )

    def on_purchase_completed(self, package_id: str, minutes: int):
        """Обработка завершения покупки"""
        logger.info(f"Purchase completed: {package_id}, {minutes} minutes")
        self.status_bar.showMessage(
            self.tr("Покупка завершена! Добавлено {} минут").format(minutes), 5000
        )

    def on_minutes_consumed(self, minutes: int):
        """Обработка потребления минут"""
        logger.info(f"Minutes consumed: {minutes}")

    def on_account_changed(self, account_data: dict):
        """Обработка изменения аккаунта (вход/выход пользователя)"""
        # Троттлим повторные переинициализации при одинаковом статусе
        now = time.time()
        status = account_data.get("status")
        if (
            status == self._mon_last_account_status
            and (now - self._mon_last_setup_time) < 5.0
        ):
            logger.debug("Skipping monetization reinit (throttled, same status)")
            return
        self._mon_last_setup_time = now
        self._mon_last_account_status = status
        # logger.debug("=== ACCOUNT CHANGED - REINITIALIZING MONETIZATION ===")
        # logger.debug(f"Account data: {account_data}")

        # Переинициализируем монетизацию
        try:
            self.setup_monetization()
        except Exception as e:
            logger.warning(f"Failed to reinitialize monetization: {e}")
            import traceback

            logger.debug(f"Traceback: {traceback.format_exc()}")

    def show_purchase_dialog(self):
        """Открыть страницу покупки минут в браузере"""
        try:
            from PySide6.QtGui import QDesktopServices
            from PySide6.QtCore import QUrl

            # Открываем веб-страницу покупки минут
            purchase_url = "https://screph.com/payments/purchase/"
            QDesktopServices.openUrl(QUrl(purchase_url))
            logger.info(f"Opened purchase page: {purchase_url}")
        except Exception as e:
            logger.error(f"Failed to open purchase page: {e}")
            QMessageBox.warning(
                self,
                self.tr("Ошибка"),
                self.tr(
                    "Не удалось открыть страницу покупки. Перейдите на https://screph.com/payments/purchase/"
                ),
            )

    def handle_low_balance_warning(self, balance: int):
        """Обработка предупреждения о низком балансе"""
        logger.warning(f"Low balance warning: {balance}")
        self.status_bar.showMessage(
            self.tr("⚠️ Низкий баланс: {} минут").format(balance), 5000
        )

    def consume_minutes_for_operation(
        self, operation_name: str, minutes_cost: int
    ) -> bool:
        """Потребить минуты для операции

        Args:
            operation_name: Название операции
            minutes_cost: Стоимость в минутах

        Returns:
            bool: True если минуты успешно потреблены
        """
        if not self.monetization_integration:
            logger.warning("Monetization not available, allowing operation")
            return True

        # Проверяем баланс
        current_balance = self.monetization_integration.get_current_balance()
        if current_balance < minutes_cost:
            QMessageBox.warning(
                self,
                self.tr("Недостаточно минут"),
                self.tr(
                    "Для операции '{}' требуется {} минут.\nВаш текущий баланс: {} минут.\n\nХотите купить дополнительные минуты?"
                ).format(operation_name, minutes_cost, current_balance),
            )
            self.show_purchase_dialog()
            return False

        # Потребляем минуты
        success = self.monetization_integration.consume_minutes(minutes_cost)
        if success:
            logger.info(f"Consumed {minutes_cost} minutes for '{operation_name}'")
            self.status_bar.showMessage(
                self.tr("Использовано {} минут для '{}'").format(
                    minutes_cost, operation_name
                ),
                3000,
            )
        else:
            logger.error(f"Failed to consume minutes for '{operation_name}'")
            QMessageBox.critical(
                self,
                self.tr("Ошибка"),
                self.tr("Не удалось списать минуты для операции '{}'").format(
                    operation_name
                ),
            )

        return success

    def get_current_balance(self) -> int:
        """Получить текущий баланс

        Returns:
            int: Текущий баланс минут
        """
        if self.monetization_integration:
            return self.monetization_integration.get_current_balance()
        return 0

    def closeEvent(self, event):
        """Обработка закрытия окна"""
        try:
            # Очищаем виджет аккаунта (включая auth сервер и таймеры)
            if hasattr(self, "account_widget") and hasattr(
                self.account_widget, "cleanup"
            ):
                self.account_widget.cleanup()

            # Отменяем регистрацию виджета в менеджере переводов
            if hasattr(self, "translation_manager"):
                self.translation_manager.language_changed.disconnect()

            # Ресурсы монетизации очищаются автоматически
            try:
                if hasattr(self, "settings_manager"):
                    self.settings_manager.flush_pending_save()
            except Exception:
                pass

            # Проверяем настройку «Закрывать программу при закрытии окна»
            close_app = True
            try:
                if hasattr(self, "settings_manager"):
                    close_app = self.settings_manager.get_setting(
                        "tray.close_app_on_window_close", True, expected_type=bool
                    )
            except Exception:
                pass

            if close_app:
                try:
                    tray_app = getattr(self, "tray_app", None)
                    if tray_app:
                        logger.info("Main window closed — exiting app via tray")
                        if hasattr(tray_app, "action_exit"):
                            tray_app.action_exit.trigger()
                        else:
                            tray_app.exit_app()
                        event.accept()
                        return
                except Exception as e:
                    logger.debug(f"Could not find tray app for exit: {e}")

            logger.info("Main window closed")
            event.accept()

        except Exception as e:
            logger.error(f"Error during window close: {e}")
            event.accept()


def run_main_window():
    """Запуск главного окна приложения"""
    app = QApplication(sys.argv)
    app.setStyleSheet(
        "QSpinBox, QDoubleSpinBox { max-width: 120px; }\n"
        "QComboBox { min-width: 0px; qproperty-sizeAdjustPolicy: AdjustToContents; qproperty-minimumContentsLength: 0; }"
    )
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    run_main_window()
