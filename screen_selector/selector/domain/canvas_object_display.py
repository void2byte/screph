"""Canvas display scope, independent of each object's saved visibility."""

from enum import StrEnum


class CanvasObjectDisplayMode(StrEnum):
    ALL = "all"
    CURRENT_IMAGE = "current_image"
    SELECTED_IMAGES = "selected_images"
