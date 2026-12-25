"""
Enhanced HSV eyedropper.

Contains classes for selecting HSV color ranges
with support for multiple selection and live preview.
"""

from dataclasses import dataclass, field
from typing import List, Tuple, Optional
from enum import Enum
import numpy as np

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage

from ..utils import get_logger

logger = get_logger(__name__)


class PipetteMode(Enum):
    """Eyedropper operating modes."""

    SINGLE = "single"  # Single selection (resets the previous one)
    ADDITIVE = "additive"  # Add to the range (Shift+Click)
    SUBTRACTIVE = "subtractive"  # Subtract from the range (Ctrl+Click)


@dataclass
class HSVPoint:
    """A point in HSV space."""

    h: int
    s: int
    v: int
    x: int = 0  # Coordinate on the image
    y: int = 0

    def as_tuple(self) -> Tuple[int, int, int]:
        return (self.h, self.s, self.v)


@dataclass
class HSVRange:
    """HSV range with support for wrap-around gaps in H."""

    h_min: int = 0
    h_max: int = 180
    s_min: int = 0
    s_max: int = 255
    v_min: int = 0
    v_max: int = 255

    # Tolerances for expanding the range
    dh: int = 10
    ds: int = 50
    dv: int = 50

    def expand_with_point(self, point: HSVPoint) -> "HSVRange":
        """Expand the range to take a new point into account."""
        new_range = HSVRange(
            h_min=min(self.h_min, max(0, point.h - self.dh)),
            h_max=max(self.h_max, min(180, point.h + self.dh)),
            s_min=min(self.s_min, max(0, point.s - self.ds)),
            s_max=max(self.s_max, min(255, point.s + self.ds)),
            v_min=min(self.v_min, max(0, point.v - self.dv)),
            v_max=max(self.v_max, min(255, point.v + self.dv)),
            dh=self.dh,
            ds=self.ds,
            dv=self.dv,
        )
        return new_range

    def contains(self, point: HSVPoint) -> bool:
        """Check whether a point falls within the range."""
        return (
            self.h_min <= point.h <= self.h_max
            and self.s_min <= point.s <= self.s_max
            and self.v_min <= point.v <= self.v_max
        )

    @classmethod
    def from_point(
        cls, point: HSVPoint, dh: int = 10, ds: int = 50, dv: int = 50
    ) -> "HSVRange":
        """Create a range from a single point."""
        return cls(
            h_min=max(0, point.h - dh),
            h_max=min(180, point.h + dh),
            s_min=max(0, point.s - ds),
            s_max=min(255, point.s + ds),
            v_min=max(0, point.v - dv),
            v_max=min(255, point.v + dv),
            dh=dh,
            ds=ds,
            dv=dv,
        )


class EnhancedPipette(QObject):
    """
    Enhanced eyedropper with multiple selection.

    Signals:
        range_changed: The range changed (HSVRange)
        point_added: A point was added (HSVPoint)
        preview_updated: The mask preview was updated (QImage)
        activated: The eyedropper was activated
        deactivated: The eyedropper was deactivated
    """

    range_changed = Signal(object)  # HSVRange
    point_added = Signal(object)  # HSVPoint
    preview_updated = Signal(object)  # QImage
    activated = Signal()
    deactivated = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._active = False
        self._mode = PipetteMode.SINGLE
        self._points: List[HSVPoint] = []
        self._current_range: Optional[HSVRange] = None
        self._source_image: Optional[np.ndarray] = None  # BGR

        # Default tolerances
        self._dh = 10
        self._ds = 50
        self._dv = 50

    @property
    def is_active(self) -> bool:
        return self._active

    @property
    def current_range(self) -> Optional[HSVRange]:
        return self._current_range

    @property
    def points(self) -> List[HSVPoint]:
        return self._points.copy()

    def activate(self) -> None:
        """Activate the eyedropper."""
        self._active = True
        logger.debug("Pipette activated")
        self.activated.emit()

    def deactivate(self) -> None:
        """Deactivate the eyedropper."""
        self._active = False
        logger.debug("Pipette deactivated")
        self.deactivated.emit()

    def set_tolerances(self, dh: int, ds: int, dv: int) -> None:
        """Set the tolerances."""
        self._dh = dh
        self._ds = ds
        self._dv = dv

    def set_source_image(self, image_bgr: np.ndarray) -> None:
        """Set the source image for the preview."""
        self._source_image = image_bgr.copy()

    def reset(self) -> None:
        """Reset the selection."""
        self._points.clear()
        self._current_range = None
        logger.debug("Pipette reset")

    def pick_color(
        self,
        x: int,
        y: int,
        image_bgr: np.ndarray,
        shift_pressed: bool = False,
        ctrl_pressed: bool = False,
    ) -> Optional[HSVRange]:
        """
        Pick the color at a point.

        Args:
            x, y: Coordinates on the image
            image_bgr: BGR image
            shift_pressed: Shift is held (additive)
            ctrl_pressed: Ctrl is held (subtractive)

        Returns:
            Updated HSV range
        """
        import cv2

        if not self._active:
            return None

        # Check the bounds
        h, w = image_bgr.shape[:2]
        if not (0 <= x < w and 0 <= y < h):
            logger.warning(f"Point ({x}, {y}) out of bounds ({w}x{h})")
            return None

        # Get the pixel color
        bgr = image_bgr[y, x]
        pixel_bgr = np.uint8([[bgr]])
        pixel_hsv = cv2.cvtColor(pixel_bgr, cv2.COLOR_BGR2HSV)[0, 0]

        point = HSVPoint(
            h=int(pixel_hsv[0]), s=int(pixel_hsv[1]), v=int(pixel_hsv[2]), x=x, y=y
        )

        # Determine the mode
        if ctrl_pressed:
            self._mode = PipetteMode.SUBTRACTIVE
        elif shift_pressed:
            self._mode = PipetteMode.ADDITIVE
        else:
            self._mode = PipetteMode.SINGLE

        # Update the range
        if self._mode == PipetteMode.SINGLE:
            self._points = [point]
            self._current_range = HSVRange.from_point(
                point, self._dh, self._ds, self._dv
            )
        elif self._mode == PipetteMode.ADDITIVE:
            self._points.append(point)
            if self._current_range is None:
                self._current_range = HSVRange.from_point(
                    point, self._dh, self._ds, self._dv
                )
            else:
                self._current_range = self._current_range.expand_with_point(point)
        # SUBTRACTIVE is not fully implemented yet

        logger.debug(
            f"Picked color at ({x}, {y}): H={point.h}, S={point.s}, V={point.v}"
        )

        self.point_added.emit(point)
        self.range_changed.emit(self._current_range)

        # Update the preview
        if self._source_image is not None:
            preview = self.create_mask_preview(self._source_image)
            self.preview_updated.emit(preview)

        return self._current_range

    def create_mask_preview(self, image_bgr: np.ndarray) -> Optional[QImage]:
        """
        Create a mask preview based on the current range.

        Args:
            image_bgr: BGR image

        Returns:
            QImage with the mask
        """
        import cv2

        if self._current_range is None:
            return None

        # Convert to HSV
        hsv = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2HSV)

        # Create the mask
        lower = np.array(
            [
                self._current_range.h_min,
                self._current_range.s_min,
                self._current_range.v_min,
            ]
        )
        upper = np.array(
            [
                self._current_range.h_max,
                self._current_range.s_max,
                self._current_range.v_max,
            ]
        )

        mask = cv2.inRange(hsv, lower, upper)

        # Create the visualization
        result = image_bgr.copy()
        result[mask == 0] = result[mask == 0] // 3  # Darken the unselected area

        # Add markers of the selected points
        for point in self._points:
            cv2.circle(result, (point.x, point.y), 5, (0, 255, 0), 2)

        # Convert to QImage
        h, w = result.shape[:2]
        rgb = cv2.cvtColor(result, cv2.COLOR_BGR2RGB)
        return QImage(rgb.data, w, h, w * 3, QImage.Format.Format_RGB888).copy()

    def apply_to_widgets(self, panel) -> None:
        """
        Apply the current range to the panel widgets.

        Args:
            panel: CVPanel
        """
        if self._current_range is None:
            return

        editor = getattr(panel, "method_params_editor", None)
        if editor:
            try:
                editor.set_mode("Color")
                editor.update_params(
                    {
                        "h_min": self._current_range.h_min,
                        "h_max": self._current_range.h_max,
                        "s_min": self._current_range.s_min,
                        "s_max": self._current_range.s_max,
                        "v_min": self._current_range.v_min,
                        "v_max": self._current_range.v_max,
                    }
                )
            except Exception:
                pass

        logger.debug(
            f"Applied range to panel: H={self._current_range.h_min}-{self._current_range.h_max}"
        )
