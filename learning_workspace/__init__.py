"""PySide6 composition for Screph image datasets and model learning."""

from .project_snapshot import export_learning_project_snapshot

from .canvas_adapter import LearningCanvasAdapter, LearningCanvasSourceError
from .coordinator import LearningWorkspaceCoordinator
from .detection_canvas import DetectionCanvasController
from .detection_panel import DetectionDatasetPanel
from .segmentation_canvas import SegmentationCanvasController
from .segmentation_panel import SegmentationDatasetPanel

__all__ = [
    "export_learning_project_snapshot",
    "LearningCanvasAdapter",
    "LearningCanvasSourceError",
    "LearningWorkspaceCoordinator",
    "DetectionCanvasController",
    "DetectionDatasetPanel",
    "SegmentationCanvasController",
    "SegmentationDatasetPanel",
]
