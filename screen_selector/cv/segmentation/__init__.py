"""
Segmentation module for the processing workspace.

Contains the logic for selecting and cutting out segments from segmentation algorithm results.
"""

from .segment_click_handler import (
    SegmentClickHandler,
    handle_existing_result_click,
    handle_existing_result_hover,
)
from .segment_extractor import SegmentExtractor
from .constants import (
    SEGMENTATION_CLICK_MODES,
    ALL_SEGMENTATION_MODES,
    is_click_mode,
    is_segmentation_mode,
)
from .modes import (
    on_apply_to_full_image_toggled,
    enable_segment_click_mode,
    disable_segment_click_mode,
    is_segment_click_mode_active,
    on_toolbar_mode_changed,
)
from .models import SegmentationResult, ExtractedSegment, SegmentationContext
from .services import (
    SegmentExtractionService,
    SegmentPersistenceService,
    SegmentUIService,
    SegmentNotificationService,
)

__all__ = [
    "SegmentClickHandler",
    "handle_existing_result_click",
    "handle_existing_result_hover",
    "SegmentExtractor",
    "SEGMENTATION_CLICK_MODES",
    "ALL_SEGMENTATION_MODES",
    "is_click_mode",
    "is_segmentation_mode",
    # Data models
    "SegmentationResult",
    "ExtractedSegment",
    "SegmentationContext",
    # Services
    "SegmentExtractionService",
    "SegmentPersistenceService",
    "SegmentUIService",
    "SegmentNotificationService",
    "on_apply_to_full_image_toggled",
    "enable_segment_click_mode",
    "disable_segment_click_mode",
    "is_segment_click_mode_active",
    "on_toolbar_mode_changed",
]
