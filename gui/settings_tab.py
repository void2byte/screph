"""
Вкладка общих настроек приложения
"""

import logging
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QCheckBox,
    QPushButton,
    QGroupBox,
    QComboBox,
    QApplication,
    QScrollArea,
    QMessageBox,
)
from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette, QColor, QGuiApplication
from settings_modules.settings_manager import SettingsManager
from translation_manager import get_translation_manager

from gui.base_tab import BaseTab
from utils.update_service import get_update_manager_state, open_update_manager

# Настройка логирования
logger = logging.getLogger(__name__)


class SettingsTab(BaseTab):
    """Вкладка общих настроек приложения"""

    def __init__(self, parent=None):
        super().__init__(parent)

        # Инициализация SettingsManager
        self.settings_manager = SettingsManager.instance()

        # Получаем менеджер переводов
        self.translation_manager = get_translation_manager()
        self.current_language = self.translation_manager.current_language

        # Подключаемся к сигналу смены языка
        self.translation_manager.language_changed.connect(
            self.on_language_changed_from_manager
        )

        # Инициализация UI
        self.setup_ui()

    def setup_ui(self):
        """Настройка интерфейса"""
        # Используем self.layout от BaseTab, устанавливаем нулевые margins
        self.layout.setContentsMargins(0, 0, 0, 0)

        # Scroll area для предотвращения сжатия UI
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setSpacing(10)

        # Группа темы интерфейса
        self.theme_group = QGroupBox(self.tr("Настройки темы"))
        theme_layout = QHBoxLayout()
        self.theme_label = QLabel(self.tr("Тема интерфейса:"))
        self.theme_combo = QComboBox()
        self.theme_combo.addItems(
            [self.tr("Системная"), self.tr("Светлая"), self.tr("Темная")]
        )
        # Инициализация из настроек
        stored = str(
            SettingsManager.instance().get_setting("ui.theme", "system")
        ).lower()
        idx_map = {"system": 0, "light": 1, "dark": 2}
        self.theme_combo.setCurrentIndex(idx_map.get(stored, 0))
        theme_layout.addWidget(self.theme_label)
        theme_layout.addWidget(self.theme_combo)
        theme_layout.addStretch()
        self.theme_group.setLayout(theme_layout)

        # Группа настроек языка
        self.language_group = QGroupBox(self.tr("Настройки языка"))
        language_layout = QVBoxLayout()

        # Создаем виджеты для выбора языка
        language_selection_layout = QHBoxLayout()
        self.language_label = QLabel(self.tr("Язык интерфейса:"))
        self.language_combo = self.translation_manager.create_language_selection_widget(
            self, "combobox"
        )

        language_selection_layout.addWidget(self.language_label)
        language_selection_layout.addWidget(self.language_combo)
        language_selection_layout.addStretch()

        # Добавляем виджеты в макет
        language_layout.addLayout(language_selection_layout)

        # Устанавливаем макет для группы
        self.language_group.setLayout(language_layout)

        # Группа обновлений
        self.updates_group = QGroupBox(self.tr("Обновления"))
        updates_layout = QVBoxLayout()
        self.current_version_label = QLabel()
        self.current_version_label.setWordWrap(True)
        self.update_channel_label = QLabel()
        self.update_channel_label.setWordWrap(True)
        self.update_manager_status_label = QLabel()
        self.update_manager_status_label.setWordWrap(True)
        self.update_repository_label = QLabel()
        self.update_repository_label.setWordWrap(True)
        self.auto_check_updates_checkbox = QCheckBox()
        self.auto_check_updates_checkbox.setChecked(
            self.settings_manager.get_setting(
                "updates.auto_check_on_startup", True, expected_type=bool
            )
        )
        self.open_update_manager_button = QPushButton(
            self.tr("Открыть менеджер обновлений")
        )
        updates_layout.addWidget(self.current_version_label)
        updates_layout.addWidget(self.update_channel_label)
        updates_layout.addWidget(self.update_manager_status_label)
        updates_layout.addWidget(self.update_repository_label)
        updates_layout.addWidget(self.auto_check_updates_checkbox)
        updates_layout.addWidget(self.open_update_manager_button)
        self.updates_group.setLayout(updates_layout)

        # Добавляем группы в content layout
        content_layout.addWidget(self.theme_group)
        content_layout.addWidget(self.language_group)
        content_layout.addWidget(self.updates_group)

        # Добавляем растягивающийся виджет для заполнения пространства
        content_layout.addStretch(1)

        # Завершаем scroll area
        scroll.setWidget(content)
        self.layout.addWidget(scroll)

        # Подключаем сигналы
        self.connect_signals()

        # Инициальная настройка переводов
        self.retranslate_ui()
        self._refresh_update_status()

    def connect_signals(self):
        """Подключение сигналов"""
        # Переключение языка уже обрабатывается TranslationManager внутри созданного комбобокса
        self.theme_combo.currentTextChanged.connect(self._on_theme_changed)

        self.auto_check_updates_checkbox.toggled.connect(
            self.on_auto_check_updates_toggled
        )
        self.open_update_manager_button.clicked.connect(
            self.on_open_update_manager_clicked
        )

    def on_language_changed(self):
        # Обработчик больше не требуется, логику смены языка ведет TranslationManager
        pass

    def _on_theme_changed(self, text: str):
        try:
            t = str(text).strip().lower()
            mapping = {
                "системная": "system",
                "светлая": "light",
                "темная": "dark",
                "system": "system",
                "light": "light",
                "dark": "dark",
            }
            mode = mapping.get(t, "system")
            SettingsManager.instance().set_setting("ui.theme", mode)
            self._apply_color_scheme(mode)
        except Exception as e:
            logger.error(f"Ошибка при смене темы: {e}")

    def on_language_changed_from_manager(self, language_code):
        """Обрабатывает сигнал смены языка от TranslationManager"""
        try:
            self.current_language = language_code

            # Синхронизируем выбранный элемент по коду языка
            self.language_combo.blockSignals(True)
            idx = self.language_combo.findData(language_code)
            if idx >= 0:
                self.language_combo.setCurrentIndex(idx)
            self.language_combo.blockSignals(False)

            # Обновляем переводы интерфейса
            self.retranslate_ui()

            logger.info(f"Язык интерфейса settings_tab обновлен на {language_code}")

        except Exception as e:
            logger.error(f"Ошибка при обработке смены языка в settings_tab: {e}")

    def on_auto_check_updates_toggled(self, checked):
        self.settings_manager.set_setting("updates.auto_check_on_startup", checked)
        logger.info(
            "Автопроверка обновлений при старте %s",
            "включена" if checked else "отключена",
        )

    def _apply_color_scheme(self, mode: str = None):
        app = QApplication.instance()
        if not app:
            return
        try:
            from gui.theme import (
                apply_global_theme,
                apply_titlebar_scheme_from_settings,
            )
        except Exception:
            apply_global_theme = None
            apply_titlebar_scheme_from_settings = None
        if mode is None:
            mode = SettingsManager.instance().get_setting("ui.theme", "system")
        if apply_global_theme:
            try:
                apply_global_theme(app)
            except Exception:
                pass
        try:
            app.setStyle("Fusion")
        except Exception:
            pass
        try:
            if apply_titlebar_scheme_from_settings:
                apply_titlebar_scheme_from_settings()
        except Exception:
            pass

    def _refresh_update_status(self):
        try:
            state = get_update_manager_state()
            self.current_version_label.setText(
                self.tr("Текущая версия: {}").format(state.version)
            )
            self.update_channel_label.setText(
                self.tr("Канал обновлений: {}").format(state.channel)
            )
            if state.maintenance_tool_path is not None:
                self.update_manager_status_label.setText(
                    self.tr("Менеджер обновлений найден: {}").format(
                        str(state.maintenance_tool_path)
                    )
                )
            else:
                self.update_manager_status_label.setText(
                    self.tr("Менеджер обновлений недоступен для этого запуска")
                )
            repository_url = state.update_repository_url or self.tr("не задан")
            self.update_repository_label.setText(
                self.tr("Репозиторий обновлений: {}").format(repository_url)
            )
            self.open_update_manager_button.setEnabled(state.is_available)
        except Exception as e:
            logger.error(f"Ошибка при обновлении статуса обновлений: {e}")
            self.current_version_label.setText(self.tr("Текущая версия: недоступна"))
            self.update_channel_label.setText(self.tr("Канал обновлений: недоступен"))
            self.update_manager_status_label.setText(
                self.tr("Не удалось определить статус менеджера обновлений")
            )
            self.update_repository_label.setText(
                self.tr("Репозиторий обновлений: недоступен")
            )
            self.open_update_manager_button.setEnabled(False)

    def on_open_update_manager_clicked(self):
        app = QApplication.instance()
        controller = getattr(app, "_screph_controller", None) if app else None
        if controller and hasattr(controller, "start_update_installation_flow"):
            if controller.start_update_installation_flow(confirm=True):
                return

        success, message = open_update_manager()
        if success:
            QMessageBox.information(
                self,
                self.tr("Обновления"),
                self.tr(
                    "Менеджер обновлений запущен.\n\nПеред применением обновления сохраните настройки и завершите активные операции."
                ),
            )
            logger.info(message)
            return
        QMessageBox.warning(self, self.tr("Обновления"), message)
        logger.warning(message)

    def _apply_dark_palette(self, app: QApplication):
        app.setStyle("Fusion")
        p = QPalette()
        p.setColor(QPalette.Window, QColor(53, 53, 53))
        p.setColor(QPalette.WindowText, QColor(255, 255, 255))
        p.setColor(QPalette.Base, QColor(35, 35, 35))
        p.setColor(QPalette.AlternateBase, QColor(53, 53, 53))
        p.setColor(QPalette.ToolTipBase, QColor(255, 255, 255))
        p.setColor(QPalette.ToolTipText, QColor(255, 255, 255))
        p.setColor(QPalette.Text, QColor(255, 255, 255))
        p.setColor(QPalette.Button, QColor(53, 53, 53))
        p.setColor(QPalette.ButtonText, QColor(255, 255, 255))
        p.setColor(QPalette.BrightText, QColor(255, 0, 0))
        p.setColor(QPalette.Link, QColor(42, 130, 218))
        p.setColor(QPalette.Highlight, QColor(42, 130, 218))
        p.setColor(QPalette.HighlightedText, QColor(0, 0, 0))
        app.setPalette(p)

    def _apply_light_palette(self, app: QApplication):
        app.setStyle("Fusion")
        app.setPalette(QPalette())

    def _detect_system_dark(self) -> bool:
        try:
            hints = QGuiApplication.styleHints()
            scheme = hints.colorScheme()
            return int(scheme) == int(Qt.ColorScheme.Dark)
        except Exception:
            try:
                from PySide6.QtCore import QSettings

                s = QSettings(
                    r"HKEY_CURRENT_USER\\Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize",
                    QSettings.NativeFormat,
                )
                v = s.value("AppsUseLightTheme", 1)
                return int(v) == 0
            except Exception:
                return False

    def load_config(self, config_data):
        """Загрузка настроек из конфигурации

        Args:
            config_data: Словарь с настройками
        """
        try:
            logger.debug("Общие настройки загружены из настроек")
        except Exception as e:
            logger.error(f"Ошибка при загрузке общих настроек: {str(e)}", exc_info=True)

    def get_config(self):
        """Получение текущих настроек

        Returns:
            dict: Словарь с настройками
        """
        return {}

    def retranslate_ui(self):
        """Обновление переводов интерфейса"""
        # Обновляем заголовки групп
        if hasattr(self, "theme_group"):
            self.theme_group.setTitle(self.tr("Настройки темы"))
        if hasattr(self, "language_group"):
            self.language_group.setTitle(self.tr("Настройки языка"))
        if hasattr(self, "updates_group"):
            self.updates_group.setTitle(self.tr("Обновления"))

        # Обновляем метки
        if hasattr(self, "theme_label"):
            self.theme_label.setText(self.tr("Тема интерфейса:"))
        if hasattr(self, "theme_combo"):
            self.theme_combo.blockSignals(True)
            current_index = self.theme_combo.currentIndex()
            self.theme_combo.clear()
            self.theme_combo.addItems(
                [self.tr("Системная"), self.tr("Светлая"), self.tr("Темная")]
            )
            self.theme_combo.setCurrentIndex(current_index)
            self.theme_combo.blockSignals(False)
        if hasattr(self, "language_label"):
            self.language_label.setText(self.tr("Язык интерфейса:"))
        # Комбобокс языков управляется TranslationManager; не переинициализируем элементы
        if hasattr(self, "language_combo"):
            try:
                self.language_combo.blockSignals(True)
                idx = self.language_combo.findData(self.current_language)
                if idx >= 0:
                    self.language_combo.setCurrentIndex(idx)
            finally:
                self.language_combo.blockSignals(False)
        if hasattr(self, "open_update_manager_button"):
            self.open_update_manager_button.setText(
                self.tr("Открыть менеджер обновлений")
            )
        if hasattr(self, "auto_check_updates_checkbox"):
            self.auto_check_updates_checkbox.setText(
                self.tr("Автоматически проверять обновления при старте")
            )
        if hasattr(self, "updates_group"):
            self._refresh_update_status()
