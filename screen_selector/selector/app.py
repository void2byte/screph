"""
Модуль для запуска приложения выделения элементов.
"""

import os
import sys
import logging
from PySide6.QtWidgets import QApplication
from utils.crash_reporting import register_exception_logger

# Добавляем путь к корневой директории проекта (на два уровня вверх)
if getattr(sys, "frozen", False):
    root_path = os.path.dirname(sys.executable)
else:
    root_path = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "..")
    )
if root_path not in sys.path:
    sys.path.insert(0, root_path)

# Используем глобальную конфигурацию логирования только если root уже не настроен
logger = logging.getLogger(__name__)
if not logging.getLogger().hasHandlers():
    try:
        from logging_config import ensure_logging_configured

        ensure_logging_configured()
        logger.info("Загружена глобальная конфигурация логирования")
    except ImportError:
        logging.basicConfig(
            level=logging.DEBUG,
            format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        )
        logger.warning("Используется локальная конфигурация логирования")

# Настраиваем путь к текущей директории
current_dir = os.path.dirname(os.path.abspath(__file__))
# sys.path.append(current_dir) # Эта строка может мешать при запуске с -m

try:
    from screen_selector.selector.main_window import MainWindow
except ImportError as e:
    logger.error(f"Ошибка импорта: {e}", exc_info=True)
    sys.exit(1)


register_exception_logger(logger)

# Хранилище для главного окна, чтобы оно не удалялось сборщиком мусора
# когда запускается из другого QApplication
_main_window_instance = None


def _clear_main_window_instance(*_args):
    global _main_window_instance
    _main_window_instance = None


def get_main_window_instance():
    return _main_window_instance


def launch_main_window(
    settings_manager=None,
    default_save_dir=None,
    q_application_instance=None,
    translation_manager=None,
    on_settings_requested_callback=None,
):
    global _main_window_instance
    try:
        if _main_window_instance:
            _main_window_instance.tools_panel.update_background_requested.emit()
            logger.info(
                "окно существует значит обрабатываем (Ctrl+Alt+S) как обновление скриншота в selector"
            )
            return _main_window_instance

        app = q_application_instance
        new_app_created = False
        if app is None:
            app = (
                QApplication.instance()
            )  # Проверяем, есть ли уже существующий экземпляр
            if app is None:
                app = QApplication(
                    sys.argv if hasattr(sys, "argv") else []
                )  # Создаем новый, если нет
                new_app_created = True
            else:
                logger.info("Используется существующий экземпляр QApplication.")
        else:
            logger.info("Используется переданный экземпляр QApplication.")
        try:
            from gui.theme import apply_global_theme

            apply_global_theme(app)
        except Exception as exc:
            logger.error("Не удалось применить глобальную тему selector: %s", exc, exc_info=True)

        # Путь для автосохранения результатов
        AUTO_SAVE_RESULTS_DIR = os.path.join(
            root_path, "automation_runtime", "project", "autosave"
        )
        os.makedirs(AUTO_SAVE_RESULTS_DIR, exist_ok=True)  # Создаем, если не существует

        # Передаем settings_manager и default_save_dir в MainWindow
        _main_window_instance = MainWindow(
            settings_manager=settings_manager,
            default_save_dir=default_save_dir,
            auto_save_base_dir=AUTO_SAVE_RESULTS_DIR,  # <-- Передаем путь
            translation_manager=translation_manager,
            on_settings_requested_callback=on_settings_requested_callback,
        )
        _main_window_instance.destroyed.connect(_clear_main_window_instance)
        _main_window_instance.show()

        # Запрашиваем скриншот для нового проекта только если это не существующее окно
        # или если это новый запуск UI.
        # Этот вызов важен для инициализации UI с фоновым изображением.
        _main_window_instance.screenshot_service.request_new_project_screenshot()

        if new_app_created:
            logger.info("Запуск нового цикла обработки событий QApplication.")
            sys.exit(app.exec())
        else:
            # Если используем существующий QApplication, просто убедимся, что окно активно
            _main_window_instance.activateWindow()
            _main_window_instance.raise_()
            logger.info(
                "Главное окно selector показано с использованием существующего QApplication."
            )

        # Возвращаем созданное главное окно
        return _main_window_instance

    except Exception as e:
        logger.error(f"Ошибка при запуске главного окна: {e}", exc_info=True)
        # Попытка закрыть приложение, если оно было создано здесь
        if new_app_created and app:
            app.quit()
        return None


if __name__ == "__main__":
    # Путь к корневой директории проекта уже определен выше как root_path
    # Он указывает на Screph_new

    # Директория для сохранения проектов по умолчанию при автономном запуске
    DEFAULT_STANDALONE_SAVE_DIR = os.path.join(
        root_path,
        "automation_runtime",
        "project",
        "autosave",
        "standalone_manual_saves",
    )
    os.makedirs(DEFAULT_STANDALONE_SAVE_DIR, exist_ok=True)
    logger.info(
        f"Автономный запуск: директория для ручного сохранения по умолчанию: {DEFAULT_STANDALONE_SAVE_DIR}"
    )

    # При автономном запуске settings_manager может быть None.
    # MainWindow и другие компоненты должны быть готовы к этому.
    # Если для базовой работы необходим SettingsManager, его нужно инициализировать здесь.
    # Пример:
    # from vision.settings_modules.settings_manager import SettingsManager
    # # Предположим, что стандартный файл настроек лежит в корне проекта
    # default_settings_file = os.path.join(root_path, "settings.json")
    # settings_manager_instance = None
    # if os.path.exists(default_settings_file):
    #     settings_manager_instance = SettingsManager(default_settings_file)
    #     logger.info(f"Автономный запуск: загружен SettingsManager из {default_settings_file}")
    # else:
    #     logger.warning(f"Автономный запуск: файл настроек {default_settings_file} не найден. SettingsManager не будет использован.")

    launch_main_window(
        settings_manager=None, default_save_dir=DEFAULT_STANDALONE_SAVE_DIR
    )


