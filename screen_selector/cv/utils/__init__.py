"""
CV UI utilities.

Contains helper functions for logging and working with ROI.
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
from .source_image_guard import (
    SourceImageGuardResult,
    real_source_pixmap,
    require_real_source_image,
)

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
    "SourceImageGuardResult",
    "real_source_pixmap",
    "require_real_source_image",
]
