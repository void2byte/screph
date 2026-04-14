"""
Утилиты для automation_runtime.

Содержит вспомогательные функции для:
- Автоматических повторов (retry)
- Скриншотов
- Логирования действий
"""

import functools
import logging
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Optional, Tuple, Callable, Any, Type, Union

import numpy as np
from PIL import Image

logger = logging.getLogger("automation_runtime.utils")

BBox = Tuple[int, int, int, int]


def retry(
    attempts: int = 3,
    delay: float = 1.0,
    backoff: float = 1.0,
    exceptions: Tuple[Type[Exception], ...] = (Exception,),
    on_retry: Optional[Callable[[Exception, int], None]] = None,
):
    """
    Декоратор для автоматических повторов при ошибках.
    
    Args:
        attempts: Максимальное количество попыток
        delay: Начальная задержка между попытками (секунды)
        backoff: Множитель увеличения задержки (1.0 = без увеличения)
        exceptions: Кортеж исключений, при которых делать повтор
        on_retry: Опциональный callback при повторе (exception, attempt_number)
    
    Example:
        @retry(attempts=3, delay=1.0)
        def unstable_operation():
            ...
    """
    def decorator(func: Callable) -> Callable:
        @functools.wraps(func)
        def wrapper(*args, **kwargs) -> Any:
            current_delay = delay
            last_exception = None
            
            for attempt in range(1, attempts + 1):
                try:
                    return func(*args, **kwargs)
                except exceptions as e:
                    last_exception = e
                    if attempt == attempts:
                        break
                    
                    if on_retry:
                        on_retry(e, attempt)
                    else:
                        logger.warning(
                            f"Попытка {attempt}/{attempts} не удалась: {e}. "
                            f"Повтор через {current_delay:.1f}с"
                        )
                    
                    time.sleep(current_delay)
                    current_delay *= backoff
            
            if last_exception is None:
                raise RuntimeError("Не удалось выполнить попытки")
            raise last_exception
        
        return wrapper
    return decorator


def take_screenshot(
    screen_capture,
    path: Optional[Union[str, Path]] = None,
    region: Optional[BBox] = None,
    format: Optional[str] = None,
    quality: Optional[int] = None,
    optimize: Optional[bool] = None,
    compress_level: Optional[int] = None,
    strip_alpha: Optional[bool] = None,
    subsampling: Optional[int] = None,
) -> Path:
    """
    Сохраняет скриншот в файл.
    
    Args:
        screen_capture: Объект ScreenCapture или RecordedScreenCapture
        path: Путь для сохранения. Если None, создаётся уникальное имя.
        region: Область захвата (left, top, right, bottom)
        format: Формат изображения ('PNG', 'JPEG', 'BMP')
        quality: Качество JPEG (1-100)
        optimize: Включить оптимизацию кодирования
        compress_level: Уровень сжатия PNG (0-9)
        strip_alpha: Удалять альфа-канал для RGB/JPEG
        subsampling: Подвыборка JPEG (0, 1, 2)
    
    Returns:
        Path к сохранённому файлу
    """
    screenshot = screen_capture.capture_screen_numpy(region)
    if screenshot is None:
        raise RuntimeError("Не удалось сделать скриншот")
    
    # Определяем путь
    env_format = os.getenv("AM_IMAGE_FORMAT")
    fmt = (format or env_format or "PNG").strip().upper()
    if path is None:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        extension = fmt.lower()
        if extension == "jpeg":
            extension = "jpg"
        path = Path(f"screenshot_{timestamp}.{extension}")
    else:
        path = Path(path)
    
    # Создаём директорию если нужно
    path.parent.mkdir(parents=True, exist_ok=True)
    
    # Сохраняем
    if screenshot.ndim == 3 and screenshot.shape[2] == 4:
        if strip_alpha is None:
            strip_alpha = os.getenv("AM_IMAGE_STRIP_ALPHA", "1").strip().lower() in {
                "1",
                "true",
                "yes",
                "on",
            }
        if strip_alpha or fmt == "JPEG":
            image = Image.fromarray(screenshot[:, :, :3])
        else:
            image = Image.fromarray(screenshot)
    else:
        image = Image.fromarray(screenshot)

    if optimize is None:
        optimize = os.getenv("AM_IMAGE_OPTIMIZE", "1").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
    if compress_level is None:
        try:
            compress_level = int(os.getenv("AM_IMAGE_COMPRESS_LEVEL", "9"))
        except Exception:
            compress_level = 9
    if quality is None:
        try:
            quality = int(os.getenv("AM_IMAGE_QUALITY", "90"))
        except Exception:
            quality = 90

    save_kwargs: dict[str, object] = {}
    if fmt == "PNG":
        save_kwargs["optimize"] = optimize
        save_kwargs["compress_level"] = compress_level
    elif fmt == "JPEG":
        save_kwargs["optimize"] = optimize
        save_kwargs["quality"] = quality
        if subsampling is None:
            subsampling_env = os.getenv("AM_IMAGE_SUBSAMPLING")
            if subsampling_env:
                try:
                    subsampling = int(subsampling_env)
                except Exception:
                    subsampling = None
        if subsampling is not None:
            save_kwargs["subsampling"] = subsampling
    image.save(path, format=fmt, **save_kwargs)
    logger.info(f"Скриншот сохранён: {path}")
    
    return path


# Глобальный обработчик для логирования
_action_logger: Optional[logging.Logger] = None
_action_log_file: Optional[Path] = None


def enable_action_logging(
    log_path: Optional[Union[str, Path]] = None,
    level: int = logging.INFO,
) -> Path:
    """
    Включает логирование всех действий в файл.
    
    Args:
        log_path: Путь к файлу лога. Если None, создаётся уникальное имя.
        level: Уровень логирования
    
    Returns:
        Path к файлу лога
    """
    global _action_logger, _action_log_file
    
    if log_path is None:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        log_path = Path(f"automation_log_{timestamp}.log")
    else:
        log_path = Path(log_path)
    
    log_path.parent.mkdir(parents=True, exist_ok=True)
    
    # Создаём логгер
    _action_logger = logging.getLogger("automation_runtime.actions")
    _action_logger.setLevel(level)
    
    # Удаляем старые обработчики
    for handler in _action_logger.handlers[:]:
        _action_logger.removeHandler(handler)
    
    # Добавляем файловый обработчик
    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    file_handler.setLevel(level)
    try:
        from logging_config import attach_global_module_filter

        attach_global_module_filter(file_handler)
    except Exception:
        pass
    
    formatter = logging.Formatter(
        "%(asctime)s - %(levelname)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    file_handler.setFormatter(formatter)
    
    _action_logger.addHandler(file_handler)
    _action_log_file = log_path
    
    _action_logger.info("=== Начало сессии автоматизации ===")
    
    return log_path


def log_action(message: str, level: int = logging.INFO):
    """Логирует действие если логирование включено."""
    global _action_logger
    if _action_logger:
        _action_logger.log(level, message)


def disable_action_logging():
    """Отключает логирование действий."""
    global _action_logger, _action_log_file
    
    if _action_logger:
        _action_logger.info("=== Конец сессии автоматизации ===")
        for handler in _action_logger.handlers[:]:
            handler.close()
            _action_logger.removeHandler(handler)
    
    _action_logger = None
    _action_log_file = None
