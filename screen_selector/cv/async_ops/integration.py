"""
Интеграция асинхронной обработки с CVPanel.

Содержит функции для инициализации и использования
асинхронной обработки в панели CV.
"""

from screen_selector.cv.contracts import CVPanelLike
from PySide6.QtWidgets import QVBoxLayout

from .processing import ProcessingManager
from .progress_widget import ProcessingProgressWidget
from ..utils import get_logger

logger = get_logger(__name__)


def init_async_processing(panel: CVPanelLike) -> None:
    """
    Инициализирует асинхронную обработку для панели.

    Args:
        panel: CVPanel для инициализации
    """
    # Создать менеджер обработки
    panel._processing_manager = ProcessingManager()

    # Создать виджет прогресса
    panel._progress_widget = ProcessingProgressWidget(panel)

    # Флаг режима асинхронной обработки
    panel._async_mode_enabled = False  # По умолчанию выключено для совместимости

    logger.debug("Async processing initialized")


def add_progress_widget_to_layout(panel: CVPanelLike, layout: QVBoxLayout) -> None:
    """
    Добавляет виджет прогресса в layout панели.

    Args:
        panel: CVPanel
        layout: Layout для добавления виджета
    """
    if hasattr(panel, "_progress_widget"):
        layout.addWidget(panel._progress_widget)


