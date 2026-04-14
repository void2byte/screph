"""
Приложение для запуска выделения элементов на экране из системного трея.
"""

import os
import sys
import logging
from datetime import datetime
from typing import Self

from PySide6.QtWidgets import (
    QApplication,
    QSystemTrayIcon,
    QMenu,
    QDialog,
    QFileDialog,
    QMessageBox,
)
from PySide6.QtGui import QIcon, QAction, QActionGroup
from PySide6.QtCore import Qt, QObject, QTimer, QTranslator, QLocale, QEvent, Slot

# Добавляем корневую директорию проекта в путь поиска модулей
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from screen_selector.tray.hotkeys import KeyboardHotkeyManager
from screen_selector.tray.settings_dialog import HotkeySettingsDialog
from settings_modules.settings_manager import SettingsManager
from settings_modules.settings_applicator import SettingsApplicator
from logging_config import ensure_logging_configured
from screen_selector.selector.app import launch_main_window
from screen_selector.shared.translation import get_translation_manager
from gui.assets import load_app_icon

# Настройка логирования только если root еще не настроен
ensure_logging_configured()
logger = logging.getLogger(__name__)


class ScreenSelectorTrayApp(QObject):
    """Приложение для запуска выделения элементов на экране из системного трея"""

    def __init__(self, settings_manager: SettingsManager, main_window=None):
        super().__init__()
        self.main_window = main_window
        self.app = (
            QApplication.instance()
        )  # Получаем существующий экземпляр QApplication
        if not self.app:
            logger.error(
                "QApplication instance not found. ScreenSelectorTrayApp should be initialized after QApplication."
            )
            return
        self.app.setQuitOnLastWindowClosed(False)

        # Определяем директорию для сохранения относительно корня проекта
        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.save_dir = os.path.join(
            project_root, "automation_runtime", "project", "autosave"
        )
        os.makedirs(self.save_dir, exist_ok=True)

        self.settings_manager = settings_manager or SettingsManager.instance()

        # Создаем применитель настроек
        self.settings_applicator = SettingsApplicator(self.settings_manager)

        # Инициализируем систему переводов через TranslationManager
        self.translation_manager = get_translation_manager(self.settings_manager)
        self.translation_manager.language_changed.connect(self.on_language_changed)

        self.current_language = self.translation_manager.get_current_language()

        # Переменная для хранения ссылки на окно голосового интерфейса
        self.voice_recognition_window = None

        # Создаем иконку в трее
        self.tray_icon = QSystemTrayIcon()
        self.tray_icon.setToolTip(self.tr("Выделение элементов на экране"))

        # Устанавливаем иконку приложения из ассетов с системным fallback
        self.tray_icon.setIcon(load_app_icon())

        # Создаем меню для иконки в трее
        self.tray_menu = QMenu()

        # Добавляем пункты меню
        self.action_select_elements = QAction(self.tr("Выделить элементы на экране"))
        self.action_select_elements.triggered.connect(self.select_elements)
        self.tray_menu.addAction(self.action_select_elements)

        self.action_manage_elements = QAction(self.tr("Настройки"))
        self.action_manage_elements.triggered.connect(self.show_main_management_window)
        self.tray_menu.addAction(self.action_manage_elements)

        self.action_element_settings = QAction(self.tr("Настройки выбора элементов"))
        self.action_element_settings.triggered.connect(self.show_element_settings)
        self.tray_menu.addAction(self.action_element_settings)

        self.action_settings = QAction(self.tr("Настройки горячих клавиш"))
        self.action_settings.triggered.connect(self.show_settings)
        self.tray_menu.addAction(self.action_settings)

        self.action_test_hotkey = QAction(self.tr("Проверить работу горячих клавиш"))
        self.action_test_hotkey.triggered.connect(self.test_hotkey)
        self.tray_menu.addAction(self.action_test_hotkey)

        self.action_voice_interface = QAction(self.tr("Голосовой интерфейс"))
        self.action_voice_interface.triggered.connect(self.run_voice_interface)
        self.tray_menu.addAction(self.action_voice_interface)

        self.tray_menu.addSeparator()

        self.action_toggle_recording = QAction(self.tr("Запись/Пауза (Ctrl+Alt+R)"))
        self.action_toggle_recording.triggered.connect(self.toggle_recording)
        self.tray_menu.addAction(self.action_toggle_recording)

        self.tray_menu.addSeparator()

        # Добавляем подменю выбора языка
        self.language_menu = self.translation_manager.create_language_selection_widget(
            self.tray_menu, "menu", title=self.tr("Выбор языка")
        )
        self.tray_menu.addMenu(self.language_menu)

        self.tray_menu.addSeparator()

        self.action_exit = QAction(self.tr("Выход"))
        self.action_exit.triggered.connect(self.exit_app)
        self.tray_menu.addAction(self.action_exit)

        # Устанавливаем меню для иконки
        self.tray_icon.setContextMenu(self.tray_menu)

        # Настраиваем горячие клавиши
        self.current_hotkey = "Ctrl+Alt+S"
        self.settings_hotkey = "F2"  # Горячая клавиша для вызова настроек
        self.record_hotkey = "Ctrl+Alt+R"  # Горячая клавиша для записи/паузы
        self.pause_hotkey = "Ctrl+Alt+P"  # Горячая клавиша для паузы (альтернативная)

        # Создаем менеджер горячих клавиш
        self.hotkey_manager = KeyboardHotkeyManager(parent=self)
        self.hotkey_manager.hotkey_triggered.connect(self.handle_hotkey_trigger)

        # Регистрируем горячие клавиши через менеджер
        self.hotkey_manager.register_hotkey(self.current_hotkey, self.select_elements)
        self.hotkey_manager.register_hotkey(
            self.settings_hotkey, self.show_element_settings
        )
        self.hotkey_manager.register_hotkey(self.record_hotkey, self.toggle_recording)
        self.hotkey_manager.register_hotkey(self.pause_hotkey, self.toggle_recording)

        # Показываем иконку в трее
        self.tray_icon.show()

        # Показываем уведомление о запуске
        self.tray_icon.showMessage(
            self.tr("Приложение запущено"),
            self.tr(
                "Screen Selector готов к работе в системном трее.\nГорячие клавиши:\n{} - Выделение элементов\n{} - Запись/Пауза\n{} - Настройки"
            ).format(self.current_hotkey, self.record_hotkey, self.settings_hotkey),
            QSystemTrayIcon.MessageIcon.Information,
            1,  # Отображать 1 секунду
        )

        logger.info("Приложение запущено")

        # Обновляем интерфейс для текущего языка
        self.retranslate_ui()

        logger.debug("Инициализация HotkeyManager завершена")

    def on_language_changed(self, lang_code: str):
        """Слот для обработки смены языка."""
        self.current_language = lang_code
        self.retranslate_ui()

        if self.main_window:
            self.main_window.retranslate_ui()
        logger.info(f"TrayApp: Язык изменен на {lang_code}")

    def handle_hotkey_trigger(self, hotkey_name):
        """Обрабатывает сигнал hotkey_triggered от менеджера горячих клавиш."""
        logger.debug(
            f"[ScreenSelectorTrayApp] Слот handle_hotkey_trigger получил сигнал для {hotkey_name}"
        )
        callback = self.hotkey_manager.callbacks.get(hotkey_name)
        if callback:
            logger.info(f"Выполнение callback для горячей клавиши {hotkey_name}")
            callback()
        else:
            logger.warning(f"Для горячей клавиши {hotkey_name} не найден callback.")

            # Fallback обработка для совместимости
            if hotkey_name == self.current_hotkey:
                self.select_elements()
            elif hotkey_name == self.settings_hotkey:
                self.show_settings()
            elif hotkey_name == self.record_hotkey:
                self.toggle_recording()
            elif hotkey_name == self.pause_hotkey:
                self.toggle_recording()
            else:
                logger.error(f"Неизвестная горячая клавиша: {hotkey_name}")

    def register_hotkey(self, hotkey_name):
        """Регистрирует горячую клавишу"""
        if hasattr(self, "hotkey_manager"):
            success = self.hotkey_manager.register_hotkey(hotkey_name)
            if success:
                logger.info(f"Горячая клавиша {hotkey_name} успешно зарегистрирована")
            else:
                logger.error(
                    f"Не удалось зарегистрировать горячую клавишу {hotkey_name}"
                )
            return success
        return False

    def test_hotkey(self):
        """Проверяет работу горячих клавиш"""
        self.tray_icon.showMessage(
            self.tr("Проверка горячих клавиш"),
            self.tr("Горячая клавиша: {}").format(self.current_hotkey),
            QSystemTrayIcon.MessageIcon.Information,
            3000,
        )
        logger.info(f"Тест горячей клавиши: {self.current_hotkey}")

    def run_voice_interface(self):
        """Запускает голосовой интерфейс"""
        try:
            # Если окно уже открыто, просто активируем его
            if (
                self.voice_recognition_window is not None
                and self.voice_recognition_window.isVisible()
            ):
                self.voice_recognition_window.raise_()
                self.voice_recognition_window.activateWindow()
                logger.info("Активировано существующее окно голосового интерфейса")
                return

            # Импортируем функцию запуска из нового модуля распознавания речи
            from voice_control.ui.speech_recognition_gui import main

            # Запускаем приложение и сохраняем ссылку на окно
            self.voice_recognition_window = main()

            # Проверяем, что окно было создано
            if self.voice_recognition_window:
                # Устанавливаем флаг, чтобы при закрытии окна оно не удаляло объект
                self.voice_recognition_window.setAttribute(
                    Qt.WidgetAttribute.WA_DeleteOnClose, False
                )
                # Выводим окно на передний план
                self.voice_recognition_window.raise_()
                self.voice_recognition_window.activateWindow()
                logger.info("Запущен голосовой интерфейс")
            else:
                logger.warning("Не удалось создать окно голосового интерфейса")

        except Exception as e:
            logger.error(f"Ошибка при запуске голосового интерфейса: {str(e)}")
            self.tray_icon.showMessage(
                self.tr("Ошибка VoiceRecognitionWindow"),
                self.tr("Не удалось запустить окно VoiceRecognitionWindow: {}").format(
                    e
                ),
                QSystemTrayIcon.MessageIcon.Warning,
                5000,
            )

    def select_elements(self):
        """Запускает selector UI для выделения элементов на экране"""
        logger.info("Запуск selector UI для выделения элементов")

        # Запускаем новый UI, передавая необходимые параметры
        main_window = launch_main_window(
            settings_manager=self.settings_manager,
            default_save_dir=self.save_dir,
            q_application_instance=self.app,
            translation_manager=self.translation_manager,
            on_settings_requested_callback=self.show_main_management_window,
        )

        # Сохраняем ссылку на главное окно для управления записью
        if main_window:
            self.set_main_window(main_window)
            logger.info(
                "Ссылка на главное окно сохранена для управления записью через горячие клавиши"
            )
        else:
            logger.error("Selector UI did not return a main window instance")

    def show_main_management_window(self):
        """Показывает главное окно настроек"""
        if self.main_window:
            self.main_window.show()
            self.main_window.raise_()
            self.main_window.activateWindow()
            logger.info("Показано главное окно настроек")
        else:
            logger.warning("Ссылка на главное окно настроек отсутствует")

    def show_element_settings(self):
        """Показывает диалог настроек выбора элементов"""
        from settings_modules.selector_settings_dialog import SelectorSettingsDialog

        try:
            # SelectorSettingsDialog должен быть способен работать только с settings_manager
            # или его нужно будет адаптировать.
            dialog = SelectorSettingsDialog(
                settings_manager=self.settings_manager,
                active_element_selector=None,  # Передаем None, т.к. старого селектора нет
            )

            if dialog.exec() == QDialog.DialogCode.Accepted:
                # SettingsApplicator также не должен ожидать старый self.selector.
                # Если он это делает, его нужно будет адаптировать.
                self.settings_applicator.apply_all_settings(
                    tray_app=self, element_selector=None  # Передаем None
                )
                self.tray_icon.showMessage(
                    self.tr("Настройки сохранены"),
                    self.tr("Настройки выбора элементов успешно применены"),
                    QSystemTrayIcon.MessageIcon.Information,
                    3000,
                )
                logger.info("Настройки выбора элементов успешно применены")
        except Exception as e:
            self.tray_icon.showMessage(
                self.tr("Ошибка настроек"),
                self.tr("Не удалось открыть настройки выбора элементов: {}").format(
                    str(e)
                ),
                QSystemTrayIcon.MessageIcon.Critical,
                5000,
            )
            logger.error(
                f"Ошибка при открытии настроек выбора элементов: {str(e)}",
                exc_info=True,
            )

    # --- Методы для управления настройками горячих клавиш ---
    def show_settings(self):
        """Показывает диалоговое окно настроек горячих клавиш"""
        dialog = HotkeySettingsDialog(None, self.current_hotkey)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            new_hotkey = dialog.get_selected_hotkey()

            # Обновляем горячую клавишу для выделения элементов
            if new_hotkey != self.current_hotkey:
                logger.info(f"Выбрана новая горячая клавиша: {new_hotkey}")
                if hasattr(self, "hotkey_manager"):
                    if self.hotkey_manager.register_hotkey(new_hotkey):
                        self.current_hotkey = new_hotkey

                        # Показываем уведомление
                        self.tray_icon.showMessage(
                            self.tr("Настройки горячих клавиш"),
                            self.tr(
                                "Горячая клавиша для выделения элементов изменена на {}"
                            ).format(self.current_hotkey),
                            QSystemTrayIcon.MessageIcon.Information,
                            3000,
                        )
                    else:
                        # Показываем уведомление о проблеме
                        self.tray_icon.showMessage(
                            self.tr("Проблема с горячими клавишами"),
                            self.tr(
                                "Не удалось зарегистрировать горячую клавишу {}. Возможно, она уже используется другим приложением."
                            ).format(new_hotkey),
                            QSystemTrayIcon.MessageIcon.Warning,
                            5000,
                        )

    def toggle_recording(self):
        """Переключает запись/паузу через горячую клавишу"""
        try:
            if not self.main_window:
                # Если главное окно не открыто, открываем его
                self.show_notification(
                    self.tr("Открытие главного окна"),
                    self.tr("Сначала откроется главное окно для управления записью"),
                )
                logger.info("Открытие главного окна для управления записью")
                self.select_elements()  # Открываем главное окно
                return

            if hasattr(self.main_window, "screen_capture_widget"):
                capture_widget = self.main_window.screen_capture_widget

                # Проверяем текущее состояние записи
                if (
                    hasattr(capture_widget, "is_recording")
                    and capture_widget.is_recording
                ):
                    if (
                        hasattr(capture_widget, "is_paused")
                        and capture_widget.is_paused
                    ):
                        # Возобновляем запись
                        capture_widget._toggle_recording()
                        self.show_notification(
                            self.tr("Запись возобновлена"),
                            self.tr("Захват экрана продолжен"),
                        )
                        logger.info("Запись возобновлена через горячую клавишу")
                    else:
                        # Ставим на паузу
                        capture_widget._toggle_recording()
                        self.show_notification(
                            self.tr("Запись приостановлена"),
                            self.tr("Захват экрана поставлен на паузу"),
                        )
                        logger.info("Запись приостановлена через горячую клавишу")
                else:
                    # Начинаем запись
                    capture_widget._toggle_recording()
                    self.show_notification(
                        self.tr("Запись начата"), self.tr("Начат захват экрана")
                    )
                    logger.info("Запись начата через горячую клавишу")
            else:
                self.show_notification(
                    self.tr("Ошибка"), self.tr("Виджет записи не найден")
                )
                logger.warning("Виджет записи не найден в главном окне")
        except Exception as e:
            logger.error(f"Ошибка при переключении записи: {e}")
            self.show_notification(
                self.tr("Ошибка"),
                self.tr("Не удалось переключить запись: {}").format(str(e)),
            )

    @Slot(str, str, int)
    def show_notification(self, title, message, duration=2000):
        """Показывает уведомление в системном трее"""
        if hasattr(self, "tray_icon"):
            self.tray_icon.showMessage(
                title, message, QSystemTrayIcon.MessageIcon.Information, duration
            )

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            logger.info("Language change event received in TrayApp, updating texts.")
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self):
        """Обновляет все тексты в UI в соответствии с текущим языком."""
        try:
            # Обновляем тексты действий
            self.action_select_elements.setText(self.tr("Выделить элементы на экране"))
            self.action_element_settings.setText(self.tr("Настройки выбора элементов"))
            self.action_settings.setText(self.tr("Настройки горячих клавиш"))
            self.action_test_hotkey.setText(self.tr("Проверить работу горячих клавиш"))
            self.action_voice_interface.setText(self.tr("Голосовой интерфейс"))
            self.action_toggle_recording.setText(self.tr("Запись/Пауза (Ctrl+Alt+R)"))
            self.action_exit.setText(self.tr("Выход"))

            # Обновляем подменю языков и показываем текущий язык в заголовке
            try:
                available = self.translation_manager.get_available_languages()
                name_by_code = {code: name for name, code in available}
                current = (
                    self.current_language
                    or self.translation_manager.get_current_language()
                )
                current_name = name_by_code.get(current, current)
                self.language_menu.setTitle(
                    self.tr("Выбор языка") + f" — {current_name}"
                )
            except Exception:
                self.language_menu.setTitle(self.tr("Выбор языка"))

            # Обновляем tooltip
            self.tray_icon.setToolTip(self.tr("Выделение элементов на экране"))

            # Обновляем тексты уведомлений (пример)
            # self.tray_icon.showMessage(
            #     self.tr("Приложение запущено"),
            #     self.tr("Screen Selector готов к работе в системном трее.\nГорячие клавиши:\n{} - Выделение элементов\n{} - Запись/Пауза\n{} - Настройки").format(self.current_hotkey, self.record_hotkey, self.settings_hotkey),
            #     QSystemTrayIcon.MessageIcon.Information,
            #     1  # Отображать 1 секунду
            # )

        except Exception as e:
            logger.error(f"Ошибка при обновлении текстов меню: {e}")

    def set_main_window(self, window):
        """Устанавливает главное окно после инициализации."""
        self.main_window = window
        # Если язык уже был изменен, нужно обновить и новое окно
        if (
            self.main_window
            and self.translation_manager.get_current_language()
            != self.translation_manager.default_language
        ):
            self.main_window.retranslate_ui()

    def exit_app(self):
        """Выход из приложения"""
        # Останавливаем менеджер горячих клавиш
        if hasattr(self, "hotkey_manager"):
            self.hotkey_manager.stop()

        # Скрываем иконку в трее
        if hasattr(self, "tray_icon"):
            self.tray_icon.hide()

        # Закрываем приложение
        QTimer.singleShot(100, self.app.quit)

    def run(self):
        """Запускает приложение"""
        return self.app.exec()


def main():
    """Основная функция"""
    app = ScreenSelectorTrayApp()
    return app.run()


if __name__ == "__main__":
    main()


