"""
Логирование и мониторинг для CV UI.

Содержит настройку структурированного логирования,
декораторы для измерения времени и контекстное логирование.
"""

import logging
import json
import time
import functools
from typing import Any, Callable, Optional, TypeVar, Dict
from datetime import datetime
from contextvars import ContextVar
from pathlib import Path

# Контекстные переменные для добавления в логи
_session_id: ContextVar[str] = ContextVar("session_id", default="")
_element_id: ContextVar[str] = ContextVar("element_id", default="")
_mode: ContextVar[str] = ContextVar("mode", default="")

# Type var для декораторов
F = TypeVar("F", bound=Callable[..., Any])


class JSONFormatter(logging.Formatter):
    """Форматтер для вывода логов в JSON."""

    def format(self, record: logging.LogRecord) -> str:
        log_data = {
            "timestamp": datetime.fromtimestamp(record.created).isoformat(),
            "level": record.levelname,
            "module": record.module,
            "function": record.funcName,
            "line": record.lineno,
            "message": record.getMessage(),
        }

        # Добавить контекст
        context = {}
        if _session_id.get():
            context["session_id"] = _session_id.get()
        if _element_id.get():
            context["element_id"] = _element_id.get()
        if _mode.get():
            context["mode"] = _mode.get()

        # Добавить extra-поля
        if hasattr(record, "extra_data"):
            context.update(record.extra_data)

        if context:
            log_data["context"] = context

        # Добавить exception если есть
        if record.exc_info:
            log_data["exception"] = self.formatException(record.exc_info)

        return json.dumps(log_data, ensure_ascii=False)


class CVUILogger(logging.LoggerAdapter):
    """Адаптер логгера с поддержкой контекста."""

    def process(self, msg: str, kwargs: Dict[str, Any]) -> tuple:
        extra = kwargs.get("extra", {})
        extra_data = extra.pop("extra_data", {})

        # Создать новый record с extra_data
        if extra_data:
            kwargs["extra"] = {**extra, "extra_data": extra_data}

        return msg, kwargs


def get_logger(name: str) -> CVUILogger:
    """Получить логгер с поддержкой CV UI контекста."""
    base_logger = logging.getLogger(f"cv.{name}")
    return CVUILogger(base_logger, {})


def setup_logging(
    level: int = logging.INFO,
    json_output: bool = False,
    log_file: Optional[Path] = None,
) -> None:
    """
    Настроить логирование для CV UI.

    Args:
        level: Уровень логирования
        json_output: Использовать JSON-формат
        log_file: Путь к файлу логов (опционально)
    """
    root_logger = logging.getLogger("cv")
    root_logger.setLevel(level)

    # Очистить существующие handlers
    root_logger.handlers.clear()

    # Форматтер
    if json_output:
        formatter = JSONFormatter()
    else:
        formatter = logging.Formatter(
            "%(asctime)s [%(levelname)s] %(name)s:%(funcName)s - %(message)s",
            datefmt="%H:%M:%S",
        )

    # Console handler
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    try:
        from logging_config import attach_global_module_filter

        attach_global_module_filter(console_handler)
    except Exception:
        pass
    root_logger.addHandler(console_handler)

    # File handler
    if log_file:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(log_file, encoding="utf-8")
        file_handler.setFormatter(formatter)
        try:
            from logging_config import attach_global_module_filter

            attach_global_module_filter(file_handler)
        except Exception:
            pass
        root_logger.addHandler(file_handler)


def set_context(
    session_id: Optional[str] = None,
    element_id: Optional[str] = None,
    mode: Optional[str] = None,
) -> None:
    """Установить контекст для последующих логов."""
    if session_id is not None:
        _session_id.set(session_id)
    if element_id is not None:
        _element_id.set(element_id)
    if mode is not None:
        _mode.set(mode)


def clear_context() -> None:
    """Очистить контекст."""
    _session_id.set("")
    _element_id.set("")
    _mode.set("")


def log_timing(logger: Optional[CVUILogger] = None, level: int = logging.DEBUG):
    """
    Декоратор для логирования времени выполнения функции.

    Args:
        logger: Логгер для вывода (если None, создаётся новый)
        level: Уровень логирования

    Usage:
        @log_timing()
        def process_image(image):
            ...
    """

    def decorator(func: F) -> F:
        nonlocal logger
        if logger is None:
            logger = get_logger(func.__module__.split(".")[-1])

        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            start = time.perf_counter()
            try:
                result = func(*args, **kwargs)
                duration_ms = (time.perf_counter() - start) * 1000
                logger.log(
                    level,
                    f"{func.__name__} completed",
                    extra={
                        "extra_data": {
                            "function": func.__name__,
                            "duration_ms": round(duration_ms, 2),
                            "status": "success",
                        }
                    },
                )
                return result
            except Exception as e:
                duration_ms = (time.perf_counter() - start) * 1000
                logger.log(
                    logging.ERROR,
                    f"{func.__name__} failed: {e}",
                    extra={
                        "extra_data": {
                            "function": func.__name__,
                            "duration_ms": round(duration_ms, 2),
                            "status": "error",
                            "error": str(e),
                        }
                    },
                )
                raise

        return wrapper  # type: ignore

    return decorator


def log_call(logger: Optional[CVUILogger] = None, level: int = logging.DEBUG):
    """
    Декоратор для логирования вызова функции.

    Args:
        logger: Логгер для вывода
        level: Уровень логирования
    """

    def decorator(func: F) -> F:
        nonlocal logger
        if logger is None:
            logger = get_logger(func.__module__.split(".")[-1])

        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            logger.log(
                level,
                f"Calling {func.__name__}",
                extra={"extra_data": {"function": func.__name__}},
            )
            return func(*args, **kwargs)

        return wrapper  # type: ignore

    return decorator


class MetricsCollector:
    """Сборщик метрик производительности."""

    def __init__(self):
        self._metrics: Dict[str, list] = {}

    def record(self, name: str, value: float) -> None:
        """Записать метрику."""
        if name not in self._metrics:
            self._metrics[name] = []
        self._metrics[name].append(
            {"value": value, "timestamp": datetime.now().isoformat()}
        )

    def get_stats(self, name: str) -> Dict[str, float]:
        """Получить статистику по метрике."""
        values = [m["value"] for m in self._metrics.get(name, [])]
        if not values:
            return {}

        return {
            "count": len(values),
            "min": min(values),
            "max": max(values),
            "avg": sum(values) / len(values),
            "last": values[-1],
        }

    def get_all_stats(self) -> Dict[str, Dict[str, float]]:
        """Получить статистику по всем метрикам."""
        return {name: self.get_stats(name) for name in self._metrics}

    def clear(self) -> None:
        """Очистить все метрики."""
        self._metrics.clear()


# Глобальный сборщик метрик
metrics = MetricsCollector()

