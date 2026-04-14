"""Модуль простого, серийного захвата изображений со сжатием без потерь."""

from .simple_capture_processor import (
    SimpleCaptureProcessor,
    CaptureSettings,
    CaptureStats,
)

__all__ = ["SimpleCaptureProcessor", "CaptureSettings", "CaptureStats"]
