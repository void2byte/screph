"""Composition widgets for the selector canvas workspace."""

from .duplicate_settings_widget import (
    CanvasDuplicateSettingsController,
    CanvasPaneSettingsDialog,
)
from .pane_widget import CanvasPaneWidget
from .workspace_widget import CanvasWorkspaceWidget

__all__ = [
    "CanvasDuplicateSettingsController",
    "CanvasPaneWidget",
    "CanvasPaneSettingsDialog",
    "CanvasWorkspaceWidget",
]
