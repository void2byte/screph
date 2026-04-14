"""
Утилиты CV UI.

Содержит вспомогательные функции для логирования и работы с ROI.
"""

from .logging import (
    get_logger,
    setup_logging,
    set_context,
    clear_context,
    log_timing,
    log_call,
    metrics,
    MetricsCollector,
    CVUILogger,
    JSONFormatter,
)
from .roi import qimage_to_numpy_bgr, get_selected_roi

__all__ = [
    # Logging
    "get_logger",
    "setup_logging",
    "set_context",
    "clear_context",
    "log_timing",
    "log_call",
    "metrics",
    "MetricsCollector",
    "CVUILogger",
    "JSONFormatter",
    # ROI
    "qimage_to_numpy_bgr",
    "get_selected_roi",
]
