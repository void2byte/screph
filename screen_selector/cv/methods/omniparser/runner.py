"""
Runner for the OmniParser operation.

Detects UI elements and converts the results
into a format compatible with the processing workspace.
"""

import logging
from typing import Dict, List, Tuple, Optional, Any

import numpy as np
from vision.model_settings_access import settings_manager_for_panel

logger = logging.getLogger(__name__)


def run_omniparser_method(
    roi_img: np.ndarray,
    params: Dict[str, Any],
    panel=None,
) -> Tuple[List[np.ndarray], Optional[np.ndarray], Dict[str, Any]]:
    """
    Run the OmniParser operation on an image.

    Args:
        roi_img: Input image (BGR numpy array)
        params: Operation parameters:
            - confidence: float (0.1-0.9)
            - enable_captioning: bool
            - interactable_only: bool
        panel: Reference to CVPanel (optional)

    Returns:
        Tuple:
            - contours: List of contours (rectangles for each element)
            - mask: Mask of all elements (optional)
            - extra_data: Additional data (labels, confidences, etc.)
    """
    from vision.cv_algorithms.omniparser import (
        run_omniparser,
        elements_to_contours,
        UIElement,
    )
    
    # Extract the parameters
    confidence = params.get("confidence", 0.3)
    enable_captioning = params.get("enable_captioning", True)
    interactable_only = params.get("interactable_only", False)
    
    try:
        # Run detection
        elements: List[UIElement] = run_omniparser(
            roi_img=roi_img,
            confidence=confidence,
            enable_captioning=enable_captioning,
            interactable_only=interactable_only,
            settings_manager=settings_manager_for_panel(panel),
        )
        
        if not elements:
            logger.info("OmniParser: no elements found")
            return [], None, {"elements": [], "count": 0}
        
        # Convert to contours for the overlay
        contours = elements_to_contours(elements, roi_img.shape)
        
        # Create the mask
        mask = _create_elements_mask(elements, roi_img.shape)
        
        # Collect extra_data (convert to native Python types for JSON)
        extra_data = {
            "elements": [e.to_dict() for e in elements],
            "count": len(elements),
            "labels": [e.label for e in elements],
            "confidences": [float(e.confidence) for e in elements],
            "bboxes": [tuple(int(x) for x in e.bbox) for e in elements],
        }
        
        logger.info(f"OmniParser: {len(elements)} elements found")
        return contours, mask, extra_data
        
    except RuntimeError as e:
        # Models are not loaded
        logger.error(f"OmniParser error: {e}")
        return [], None, {"error": str(e), "count": 0}
        
    except Exception as e:
        logger.exception("OmniParser unexpected error")
        return [], None, {"error": str(e), "count": 0}


def _create_elements_mask(
    elements: List,
    image_shape: Tuple[int, int, int],
) -> np.ndarray:
    """
    Create a binary mask for all UI elements.

    Args:
        elements: List of UIElement
        image_shape: Image dimensions (height, width, channels)

    Returns:
        Binary mask (255 for elements, 0 for background)
    """
    import cv2
    
    height, width = image_shape[:2]
    mask = np.zeros((height, width), dtype=np.uint8)
    
    for elem in elements:
        x1, y1, x2, y2 = elem.bbox
        # Clamp the coordinates
        x1, y1 = max(0, x1), max(0, y1)
        x2, y2 = min(width, x2), min(height, y2)
        # Fill the rectangle
        mask[y1:y2, x1:x2] = 255
    
    return mask


def get_element_at_point(
    elements_data: Dict[str, Any],
    point: Tuple[int, int],
) -> Optional[Dict[str, Any]]:
    """
    Find the element at the specified point.

    Args:
        elements_data: extra_data from run_omniparser_method
        point: Point coordinates (x, y)

    Returns:
        Dictionary with element information, or None
    """
    if "elements" not in elements_data:
        return None
    
    x, y = point
    
    for elem in elements_data["elements"]:
        bbox = elem["bbox"]
        x1, y1, x2, y2 = bbox
        if x1 <= x <= x2 and y1 <= y <= y2:
            return elem
    
    return None


def format_element_info(element: Dict[str, Any]) -> str:
    """
    Format element information for display.

    Args:
        element: Dictionary with element information

    Returns:
        String with the information
    """
    lines = []
    
    label = element.get("label", "Unknown")
    lines.append(f"Label: {label}")
    
    confidence = element.get("confidence", 0)
    lines.append(f"Confidence: {confidence:.1%}")
    
    class_name = element.get("class", "unknown")
    lines.append(f"Class: {class_name}")
    
    if element.get("interactable"):
        lines.append("Interactable: yes")
    
    bbox = element.get("bbox", (0, 0, 0, 0))
    x1, y1, x2, y2 = bbox
    lines.append(f"Position: ({x1}, {y1}) - ({x2}, {y2})")
    lines.append(f"Size: {x2-x1}×{y2-y1} px")
    
    return "\n".join(lines)
