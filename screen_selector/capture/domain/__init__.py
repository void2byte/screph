"""Модели данных для screen_capture_widget."""

from .frame_manager import FrameManager
from .statistics_manager import StatisticsManager
from .capture_settings import CaptureSettings, ImageSeriesSettings

__all__ = ["FrameManager", "StatisticsManager", "CaptureSettings", "ImageSeriesSettings"]
