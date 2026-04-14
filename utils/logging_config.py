"""
Централизованная конфигурация логирования для проекта Screph.
"""

import logging
import sys
import os


def setup_logging(log_level="INFO", log_file=None):
    """
    Настраивает корневой логгер для всего приложения.

    Args:
        log_level (str): Уровень логирования (DEBUG, INFO, WARNING, ERROR).
        log_file (str, optional): Путь к файлу для сохранения логов. Defaults to None.
    """
    # Сброс всех предыдущих настроек
    logging.root.handlers = []

    root_logger = logging.getLogger()
    root_logger.setLevel(getattr(logging, log_level.upper()))

    formatter = logging.Formatter(
        "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    )

    # Настройка вывода в консоль
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)
    try:
        from logging_config import attach_global_module_filter

        attach_global_module_filter(console_handler)
    except Exception:
        pass
    root_logger.addHandler(console_handler)

    # Настройка вывода в файл, если указан
    if log_file:
        log_dir = os.path.dirname(log_file)
        if log_dir:
            os.makedirs(log_dir, exist_ok=True)
        file_handler = logging.FileHandler(log_file, mode="a", encoding="utf-8")
        file_handler.setFormatter(formatter)
        try:
            from logging_config import attach_global_module_filter

            attach_global_module_filter(file_handler)
        except Exception:
            pass
        root_logger.addHandler(file_handler)

    # Настройка кодировки для Windows
    if sys.platform == "win32":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
            sys.stderr.reconfigure(encoding="utf-8")
        except (TypeError, AttributeError):
            # Для сред, где reconfigure недоступен (например, некоторые IDE)
            pass

    logging.info(
        f"Логирование настроено. Уровень: {log_level}, Файл: {log_file or 'Нет'}"
    )
