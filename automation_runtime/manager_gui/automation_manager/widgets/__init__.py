# Automation Manager Widgets
from .base_widgets import ImagePreviewWidget, LogPanel
from .playback_controls import PlaybackControlsWidget
from .log_toolbar import LogToolbar
from .script_history import ScriptHistoryWidget
from .zoomable_preview import ZoomablePreviewWidget
from .ocr_status import OcrStatusWidget

__all__ = [
    "ImagePreviewWidget",
    "LogPanel",
    "PlaybackControlsWidget",
    "LogToolbar",
    "ScriptHistoryWidget",
    "ZoomablePreviewWidget",
    "OcrStatusWidget",
]

