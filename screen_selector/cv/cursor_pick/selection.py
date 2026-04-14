from typing import List, Optional, Tuple

import cv2
import logging

logger = logging.getLogger(__name__)


def _point_in_contour(contour, x: float, y: float) -> bool:
    try:
        return cv2.pointPolygonTest(contour, (float(x), float(y)), False) >= 0
    except Exception:
        return False


def find_indices_at_point(
    contours: list, roi_rect, cursor_pos: Tuple[int, int]
) -> List[int]:
    if not contours:
        return []
    local_x = cursor_pos[0] - roi_rect.x()
    local_y = cursor_pos[1] - roi_rect.y()
    return [i for i, c in enumerate(contours) if _point_in_contour(c, local_x, local_y)]
