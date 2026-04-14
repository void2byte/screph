"""
Модуль асинхронной обработки CV (async_ops).

Содержит классы для фоновой обработки изображений
с поддержкой прогресса и отмены.
"""

from .processing import (
    ProcessingTask,
    ProcessingRequest,
    ProcessingSignals,
    ProcessingManager,
)
from .integration import (
    init_async_processing,
)
from .progress_widget import ProcessingProgressWidget

__all__ = [
    "ProcessingTask",
    "ProcessingRequest",
    "ProcessingSignals",
    "ProcessingManager",
    "ProcessingProgressWidget",
    "init_async_processing",
]
