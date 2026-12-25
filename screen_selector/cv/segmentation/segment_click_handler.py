"""
Handler for segment selection by click.

Manages the segment selection mode on the canvas and the search for a contour by click.
"""

import logging
from typing import Optional, Tuple, List
import cv2
import numpy as np
from PySide6.QtCore import QCoreApplication

logger = logging.getLogger(__name__)


class SegmentClickHandler:
    """
    Handler for selecting a segment by clicking on the canvas.

    For segmentation algorithms (Seg-GrabCut, Seg-Watershed, Seg-Superpixels, Seg-YOLO)
    with the "Full image" mode enabled, the user can click on an object
    to cut it out instead of selecting an ROI.
    """

    def __init__(self, panel):
        """
        Args:
            panel: Reference to CVPanel for access to UI and data
        """
        self.panel = panel
        self._is_active = False
        self._selected_idx = None
        self._selected_indices: List[int] = []  # For multiple selection (Ctrl+Click)
        self._hover_idx = None

    @property
    def is_active(self) -> bool:
        """Whether segment selection by click is active."""
        return self._is_active and self.panel._full_image_contours is not None

    @property
    def selected_segment_idx(self) -> Optional[int]:
        """Index of the selected segment (the last selected)."""
        return self._selected_idx

    @property
    def selected_segment_indices(self) -> List[int]:
        """List of indices of selected segments (for multiple selection)."""
        return self._selected_indices.copy()

    def enable(self):
        """Turns on segment selection by click."""
        from PySide6.QtCore import Qt

        self._is_active = True
        self._selected_idx = None
        self._selected_indices = []  # Clear the multiple selection

        # Set the "pointing hand" cursor on the canvas
        try:
            view = getattr(self.panel.mw, "active_canvas_view", None) or self.panel.mw.canvas_view
            view.setCursor(Qt.CursorShape.PointingHandCursor)
        except Exception:
            pass

        logger.info(
            "Segment selection mode enabled. Click on an object (Ctrl+click for multiple selection)."
        )

    def disable(self):
        """Turns off segment selection by click."""
        from PySide6.QtCore import Qt

        self._is_active = False
        self._selected_idx = None
        self._selected_indices = []  # Clear the multiple selection

        # Restore the cursor
        try:
            view = getattr(self.panel.mw, "active_canvas_view", None) or self.panel.mw.canvas_view
            view.setCursor(Qt.CursorShape.ArrowCursor)
        except Exception:
            pass

    def clear_selection(self):
        """Clears the segment selection without turning the mode off."""
        self._selected_idx = None
        self._selected_indices = []
        logger.debug("SegmentClickHandler: Selection cleared")

    def find_contour_at_point(
        self, pos_x: int, pos_y: int, max_radius: float = 50.0
    ) -> Optional[int]:
        """
        Finds a contour by click coordinates.

        Search strategy (unified):
        1. Exact hit inside a contour (pointPolygonTest >= 0)
        2. Nearest contour within max_radius

        Args:
            pos_x, pos_y: Point coordinates
            max_radius: Maximum search radius (50px by default)

        Returns:
            Index of the found contour, or None
        """
        contours = self.panel._full_image_contours
        if contours is None or len(contours) == 0:
            logger.warning(
                "SegmentClickHandler.find_contour_at_point: No contours for mode '%s' (pos=%s,%s)",
                getattr(self.panel, "_full_image_mode", "unknown"),
                pos_x,
                pos_y,
            )
            return None

        try:
            # A single strategy: use _find_contour_in_radius, which
            # first checks for an exact hit, then the nearest one within the radius
            idx = self._find_contour_in_radius(pos_x, pos_y, max_radius=max_radius)
            if idx is not None:
                return idx

            logger.debug(
                "SegmentClickHandler.find_contour_at_point: Contour not found within %.0fpx radius (pos=%s,%s, mode=%s)",
                max_radius,
                pos_x,
                pos_y,
                getattr(self.panel, "_full_image_mode", "unknown"),
            )
        except Exception as e:
            logger.exception(
                "SegmentClickHandler.find_contour_at_point: Error searching for a contour (pos=%s,%s): %s",
                pos_x,
                pos_y,
                e,
            )
        return None

    def handle_click(self, pos_x: int, pos_y: int, ctrl_pressed: bool = False) -> bool:
        """
        Handles a click on the canvas.

        Args:
            pos_x, pos_y: Click coordinates
            ctrl_pressed: True if Ctrl is held (multiple selection)

        Returns:
            bool: True if a segment was found
        """
        if not self.is_active:
            logger.warning(
                "SegmentClickHandler.handle_click: Mode is not active or there are no contours (pos=%s,%s, mode=%s)",
                pos_x,
                pos_y,
                getattr(self.panel, "_full_image_mode", "unknown"),
            )
            return False
        try:
            logger.debug(
                "SegmentClickHandler.handle_click: Click on the image (pos=%s,%s, mode=%s, ctrl=%s)",
                pos_x,
                pos_y,
                getattr(self.panel, "_full_image_mode", "unknown"),
                ctrl_pressed,
            )
            clicked_idx = self.find_contour_at_point(pos_x, pos_y)
            if clicked_idx is None:
                logger.info(
                    "SegmentClickHandler: Click (%s,%s) did not hit any contour (mode=%s)",
                    pos_x,
                    pos_y,
                    getattr(self.panel, "_full_image_mode", "unknown"),
                )
                return False

            # Handle multiple selection (Ctrl+Click)
            if ctrl_pressed:
                if clicked_idx in self._selected_indices:
                    # Deselect the segment
                    self._selected_indices.remove(clicked_idx)
                    logger.info(
                        "SegmentClickHandler: Segment #%s removed from the selection (total: %s)",
                        clicked_idx,
                        len(self._selected_indices),
                    )
                else:
                    # Add the segment to the selection
                    self._selected_indices.append(clicked_idx)
                    logger.info(
                        "SegmentClickHandler: Segment #%s added to the selection (total: %s)",
                        clicked_idx,
                        len(self._selected_indices),
                    )
                # Set the last selected one as current
                self._selected_idx = clicked_idx if self._selected_indices else None
            else:
                # Plain click — single selection
                logger.info("SegmentClickHandler: Segment #%s selected", clicked_idx)
                self._selected_idx = clicked_idx
                self._selected_indices = [clicked_idx]

            return True
        except Exception as e:
            logger.exception(
                "SegmentClickHandler.handle_click: Error handling click (pos=%s,%s): %s",
                pos_x,
                pos_y,
                e,
            )
            return False

    def _find_contour_in_radius(
        self, pos_x: int, pos_y: int, max_radius: float = 50.0
    ) -> Optional[int]:
        """
        Finds a contour within a given radius of a point.

        First checks for an exact hit (inside a contour),
        then looks for the nearest contour by distance to the boundary.

        Args:
            pos_x, pos_y: Point coordinates
            max_radius: Maximum search radius (in pixels)

        Returns:
            Index of the found contour, or None
        """
        contours = self.panel._full_image_contours
        if contours is None or len(contours) == 0:
            return None

        best_idx = None
        best_dist = float("inf")

        for idx, contour in enumerate(contours):
            # pointPolygonTest returns:
            # > 0: the point is inside the contour
            # = 0: the point is on the boundary
            # < 0: the point is outside (absolute value = distance to the boundary)
            dist = cv2.pointPolygonTest(contour, (float(pos_x), float(pos_y)), True)

            if dist >= 0:
                # The point is inside or on the boundary — return immediately
                return idx

            # The point is outside — check the distance
            abs_dist = abs(dist)
            if abs_dist < best_dist and abs_dist <= max_radius:
                best_dist = abs_dist
                best_idx = idx

        return best_idx

    def handle_hover(self, pos_x: int, pos_y: int) -> Optional[int]:
        """
        Handles cursor hover — highlights the contour under the cursor.

        Uses the same search logic as handle_click:
        1. First looks for an exact hit inside a contour
        2. If there is no hit, looks for the nearest contour within a 50px radius

        Args:
            pos_x, pos_y: Cursor coordinates (in image coordinates)

        Returns:
            Index of the contour under the cursor, or None
        """
        if not self.is_active:
            return None
        try:
            # Use the unified search logic (as in click)
            idx = self._find_contour_in_radius(pos_x, pos_y, max_radius=50.0)

            # If the index has not changed, do not update the UI
            if idx == self._hover_idx:
                return idx

            self._hover_idx = idx

            # Update the highlight
            try:
                if hasattr(self.panel, "set_hover_segment"):
                    self.panel.set_hover_segment(idx)
            except Exception as e:
                logger.exception(
                    "SegmentClickHandler.handle_hover: Error highlighting segment #%s (pos=%s,%s): %s",
                    idx,
                    pos_x,
                    pos_y,
                    e,
                )
            return idx
        except Exception as e:
            logger.exception(
                "SegmentClickHandler.handle_hover: Error handling hover (pos=%s,%s): %s",
                pos_x,
                pos_y,
                e,
            )
            return None

    def get_contour_info(self, contour_idx: int) -> Optional[dict]:
        """
        Returns information about a contour.

        Args:
            contour_idx: Contour index

        Returns:
            dict with information: bbox, area, center, etc.
        """
        contours = self.panel._full_image_contours
        if contours is None or contour_idx >= len(contours):
            return None

        contour = contours[contour_idx]
        x, y, w, h = cv2.boundingRect(contour)
        area = cv2.contourArea(contour)

        # Center of mass
        M = cv2.moments(contour)
        if M["m00"] != 0:
            cx = int(M["m10"] / M["m00"])
            cy = int(M["m01"] / M["m00"])
        else:
            cx, cy = x + w // 2, y + h // 2

        return {
            "index": contour_idx,
            "bbox": (x, y, w, h),
            "area": area,
            "center": (cx, cy),
            "contour": contour,
        }


def handle_existing_result_click(
    panel,
    pos_x: int,
    pos_y: int,
    *,
    ctrl_pressed: bool = False,
) -> bool:
    """Select from an already-produced full-image segmentation result."""

    if not panel.is_segment_click_mode():
        return False
    handler = panel._segment_click_handler
    extractor = panel._segment_extractor
    if not handler.handle_click(pos_x, pos_y, ctrl_pressed=ctrl_pressed):
        return False
    selected = handler.selected_segment_indices
    if not selected:
        return True
    if ctrl_pressed:
        extractor.highlight_selected_segments(selected)
        label = getattr(panel, "metrics_label", None)
        if label is not None:
            label.setText(
                QCoreApplication.translate(
                    "CVPanel", "Selected segments: %1. Use Save segments."
                ).replace(
                    "%1", str(len(selected))
                )
            )
        return True
    if len(selected) > 1:
        extractor.extract_multiple_segments(selected)
    elif handler.selected_segment_idx is not None:
        extractor.extract_and_update_panel(handler.selected_segment_idx)
    return True


def handle_existing_result_hover(panel, pos_x: int, pos_y: int) -> bool:
    if not panel.is_segment_click_mode():
        return False
    handler = getattr(panel, "_segment_click_handler", None)
    if handler is None:
        return False
    return handler.handle_hover(pos_x, pos_y) is not None
