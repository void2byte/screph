"""
Logging and monitoring for the CV UI.

Contains the setup of structured logging,
decorators for timing and contextual logging.
"""

import logging
import json
import time
import functools
from typing import Any, Callable, Optional, TypeVar, Dict
from datetime import datetime
from contextvars import ContextVar
from pathlib import Path

# Context variables to add to logs
_session_id: ContextVar[str] = ContextVar("session_id", default="")
_element_id: ContextVar[str] = ContextVar("element_id", default="")
_mode: ContextVar[str] = ContextVar("mode", default="")

# Type var for decorators
F = TypeVar("F", bound=Callable[..., Any])


class JSONFormatter(logging.Formatter):
    """Formatter for writing logs as JSON."""

    def format(self, record: logging.LogRecord) -> str:
        log_data = {
            "timestamp": datetime.fromtimestamp(record.created).isoformat(),
            "level": record.levelname,
            "module": record.module,
            "function": record.funcName,
            "line": record.lineno,
            "message": record.getMessage(),
        }

        # Add the context
        context = {}
        if _session_id.get():
            context["session_id"] = _session_id.get()
        if _element_id.get():
            context["element_id"] = _element_id.get()
        if _mode.get():
            context["mode"] = _mode.get()

        # Add the extra fields
        if hasattr(record, "extra_data"):
            context.update(record.extra_data)

        if context:
            log_data["context"] = context

        # Add the exception if there is one
        if record.exc_info:
            log_data["exception"] = self.formatException(record.exc_info)

        return json.dumps(log_data, ensure_ascii=False)


class CVUILogger(logging.LoggerAdapter):
    """Logger adapter with context support."""

    def process(self, msg: str, kwargs: Dict[str, Any]) -> tuple:
        extra = kwargs.get("extra", {})
        extra_data = extra.pop("extra_data", {})

        # Create a new record with extra_data
        if extra_data:
            kwargs["extra"] = {**extra, "extra_data": extra_data}

        return msg, kwargs


def get_logger(name: str) -> CVUILogger:
    """Get a logger with CV UI context support."""
    base_logger = logging.getLogger(f"cv.{name}")
    return CVUILogger(base_logger, {})


def setup_logging(
    level: int = logging.INFO,
    json_output: bool = False,
    log_file: Optional[Path] = None,
) -> None:
    """
    Configure logging for the CV UI.

    Args:
        level: Logging level
        json_output: Use JSON format
        log_file: Path to the log file (optional)
    """
    root_logger = logging.getLogger("cv")
    root_logger.setLevel(level)

    # Clear existing handlers
    root_logger.handlers.clear()

    # Formatter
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
    """Set the context for subsequent log records."""
    if session_id is not None:
        _session_id.set(session_id)
    if element_id is not None:
        _element_id.set(element_id)
    if mode is not None:
        _mode.set(mode)


def clear_context() -> None:
    """Clear the context."""
    _session_id.set("")
    _element_id.set("")
    _mode.set("")


def log_timing(logger: Optional[CVUILogger] = None, level: int = logging.DEBUG):
    """
    Decorator for logging the execution time of a function.

    Args:
        logger: Logger for output (if None, a new one is created)
        level: Logging level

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
    Decorator for logging a function call.

    Args:
        logger: Logger for output
        level: Logging level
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
    """Performance metrics collector."""

    def __init__(self):
        self._metrics: Dict[str, list] = {}

    def record(self, name: str, value: float) -> None:
        """Record a metric."""
        if name not in self._metrics:
            self._metrics[name] = []
        self._metrics[name].append(
            {"value": value, "timestamp": datetime.now().isoformat()}
        )

    def get_stats(self, name: str) -> Dict[str, float]:
        """Get statistics for a metric."""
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
        """Get statistics for all metrics."""
        return {name: self.get_stats(name) for name in self._metrics}

    def clear(self) -> None:
        """Clear all metrics."""
        self._metrics.clear()


# Global metrics collector
metrics = MetricsCollector()

