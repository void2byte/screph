"""
CV tools module.

Contains the eyedropper, batch processing and export.
"""

from .pipette import EnhancedPipette, HSVRange, HSVPoint, PipetteMode
from .batch import (
    BatchProcessingTask,
    BatchProgressDialog,
    BatchResult,
    BatchElementResult,
    apply_batch_with_progress,
)
from .export import (
    AutomationExportManager,
    ElementInfo,
    PyAutoGUIExporter,
    SeleniumExporter,
    PlaywrightExporter,
    JSONExporter,
    CSVExporter,
)

__all__ = [
    # Pipette
    "EnhancedPipette",
    "HSVRange",
    "HSVPoint",
    "PipetteMode",
    # Batch
    "BatchProcessingTask",
    "BatchProgressDialog",
    "BatchResult",
    "BatchElementResult",
    "apply_batch_with_progress",
    # Export
    "AutomationExportManager",
    "ElementInfo",
    "PyAutoGUIExporter",
    "SeleniumExporter",
    "PlaywrightExporter",
    "JSONExporter",
    "CSVExporter",
]
