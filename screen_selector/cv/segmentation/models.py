"""
Data models for the segmentation module.

Contains dataclasses that unify the storage and transfer
of segmentation results between system components.
"""

from dataclasses import dataclass, field
from typing import Optional, List, Dict, Any, Tuple
from datetime import datetime
import uuid
import numpy as np


# Lazy import of QRectF to avoid circular dependencies
def _get_qrectf_type():
    from PySide6.QtCore import QRectF

    return QRectF


@dataclass
class SegmentationResult:
    """
    Result of applying a segmentation algorithm.

    Used to unify the storage of results
    instead of scattered panel attributes.

    Attributes:
        mask: Binary mask (numpy array, uint8)
        contours: List of contours (list of numpy arrays)
        mode: Algorithm name ('Seg-YOLO', 'Seg-GrabCut', etc.)
        roi_rect: Region of interest (QRectF, or None for the full image)
        metrics: Algorithm metrics (dict)
        timestamp: Creation time
        is_full_image: True if the mask is for the whole image
    """

    mask: Optional[np.ndarray] = None
    contours: List[np.ndarray] = field(default_factory=list)
    mode: str = ""
    roi_rect: Optional[Any] = None  # QRectF; Any is used to avoid the import
    metrics: Dict[str, Any] = field(default_factory=dict)
    timestamp: datetime = field(default_factory=datetime.now)
    is_full_image: bool = False

    @property
    def contours_count(self) -> int:
        """Number of contours found."""
        return len(self.contours) if self.contours else 0

    @property
    def has_data(self) -> bool:
        """Whether there is data in the result."""
        return self.mask is not None

    @property
    def mask_pixels(self) -> int:
        """Number of mask pixels (non-zero)."""
        if self.mask is None:
            return 0
        return int(np.count_nonzero(self.mask))

    def get_contour(self, idx: int) -> Optional[np.ndarray]:
        """Returns the contour by index, or None."""
        if self.contours is None or idx >= len(self.contours):
            return None
        return self.contours[idx]

    def clear(self):
        """Clears all data."""
        self.mask = None
        self.contours = []
        self.mode = ""
        self.roi_rect = None
        self.metrics = {}
        self.is_full_image = False


@dataclass
class ExtractedSegment:
    """
    A segment extracted from an image.

    Contains all data about the cut-out object.

    Attributes:
        contour_idx: Contour index in the source list
        rgba_image: RGBA image of the segment (numpy array)
        bbox: Bounding box (x, y, w, h)
        area: Contour area
        center: Center of mass (cx, cy)
        contour: Source contour (numpy array)
        saved_path: Path to the saved file (if saved)
        element_id: ID of the created ScreenElement (if created)
    """

    contour_idx: int
    rgba_image: np.ndarray
    bbox: Tuple[int, int, int, int]  # (x, y, w, h)
    area: float
    center: Tuple[int, int]  # (cx, cy)
    contour: np.ndarray
    saved_path: Optional[str] = None
    element_id: Optional[str] = None

    @property
    def width(self) -> int:
        return self.bbox[2]

    @property
    def height(self) -> int:
        return self.bbox[3]

    @property
    def x(self) -> int:
        return self.bbox[0]

    @property
    def y(self) -> int:
        return self.bbox[1]


@dataclass
class SegmentationContext:
    """
    Context for segmentation algorithms.

    Instead of accessing panel widgets directly, algorithms
    receive this context with the necessary parameters.

    This improves testability and reduces coupling.
    """

    # Canny/Edges parameters
    threshold1: int = 50
    threshold2: int = 150
    blur: int = 3

    # HSV parameters
    h_range: Tuple[int, int] = (0, 179)
    s_range: Tuple[int, int] = (0, 255)
    v_range: Tuple[int, int] = (0, 255)

    # Morphological operations
    open_k: int = 0
    close_k: int = 0
    erode_k: int = 0
    dilate_k: int = 0

    # Contour filters
    contour_area_min: float = 10.0
    contour_area_max: float = 1000000.0
    contour_circ_min: float = 0.0

    # Output modes
    output_mode: str = "auto"  # 'auto', 'cutout', 'binary', 'grayscale'
    result_mode: str = "segmentation"  # 'segmentation', 'structures'

    # YOLO parameters
    yolo_model: str = "yolov8n-seg.pt"
    yolo_confidence: float = 0.5
    yolo_pick_strategy: str = "all"  # 'all', 'center', 'largest'
    yolo_classes: List[str] = field(default_factory=list)

    # GrabCut
    grabcut_iterations: int = 5

    # Superpixels
    superpixel_region_size: int = 20
    superpixel_ruler: float = 10.0

    # KMeans
    kmeans_clusters: int = 3

    # Hough Lines
    hough_line_min_length: int = 20
    hough_line_max_gap: int = 10

    # Hough Circles
    hough_circle_dp: float = 1.0
    hough_circle_min_dist: int = 20

    # Connected Components
    components_area_min: int = 10
    components_area_max: int = 1000000

    @property
    def gc_iterations(self) -> int:
        return int(self.grabcut_iterations)

    @gc_iterations.setter
    def gc_iterations(self, value: int) -> None:
        self.grabcut_iterations = int(value or 0)

    @property
    def sp_region(self) -> int:
        return int(self.superpixel_region_size)

    @sp_region.setter
    def sp_region(self, value: int) -> None:
        self.superpixel_region_size = int(value or 0)

    @property
    def sp_ruler(self) -> float:
        return float(self.superpixel_ruler)

    @sp_ruler.setter
    def sp_ruler(self, value: float) -> None:
        self.superpixel_ruler = float(value or 0.0)

    @property
    def kmeans_k(self) -> int:
        return int(self.kmeans_clusters)

    @kmeans_k.setter
    def kmeans_k(self, value: int) -> None:
        self.kmeans_clusters = int(value or 0)

    @property
    def hough_min_len(self) -> int:
        return int(self.hough_line_min_length)

    @hough_min_len.setter
    def hough_min_len(self, value: int) -> None:
        self.hough_line_min_length = int(value or 0)

    @property
    def hough_max_gap(self) -> int:
        return int(self.hough_line_max_gap)

    @hough_max_gap.setter
    def hough_max_gap(self, value: int) -> None:
        self.hough_line_max_gap = int(value or 0)

    @property
    def hough_dp(self) -> float:
        return float(self.hough_circle_dp)

    @hough_dp.setter
    def hough_dp(self, value: float) -> None:
        self.hough_circle_dp = float(value or 0.0)

    @property
    def hough_min_dist(self) -> int:
        return int(self.hough_circle_min_dist)

    @hough_min_dist.setter
    def hough_min_dist(self, value: int) -> None:
        self.hough_circle_min_dist = int(value or 0)

    @property
    def cc_area_min(self) -> int:
        return int(self.components_area_min)

    @cc_area_min.setter
    def cc_area_min(self, value: int) -> None:
        self.components_area_min = int(value or 0)

    @property
    def cc_area_max(self) -> int:
        return int(self.components_area_max)

    @cc_area_max.setter
    def cc_area_max(self, value: int) -> None:
        self.components_area_max = int(value or 0)

    @classmethod
    def from_panel(cls, panel) -> "SegmentationContext":
        """
        Creates a context from the CVPanel panel widgets.

        Args:
            panel: CVPanel instance

        Returns:
            SegmentationContext with the current parameter values
        """

        # Safely get a value from a widget
        def safe_get(widget, attr="value", default=0):
            try:
                if hasattr(widget, attr):
                    return getattr(widget, attr)()
                return default
            except Exception:
                return default

        # Safely get data from a ComboBox
        def safe_get_data(widget, default=""):
            try:
                if hasattr(widget, "currentData"):
                    return widget.currentData() or default
                return default
            except Exception:
                return default

        # Safely get text from a LineEdit
        def safe_get_text(widget, default=""):
            try:
                if hasattr(widget, "text"):
                    return widget.text().strip() or default
                return default
            except Exception:
                return default

        # Get the user's YOLO classes
        yolo_classes = []
        if hasattr(panel, "yolo_classes_edit"):
            text = safe_get_text(panel.yolo_classes_edit, "")
            if text:
                yolo_classes = [c.strip() for c in text.split(",") if c.strip()]

        output_mode = (
            safe_get_data(panel.output_mode_box, "auto")
            if hasattr(panel, "output_mode_box")
            else "auto"
        )

        return cls(
            # Canny
            threshold1=safe_get(panel.threshold1),
            threshold2=safe_get(panel.threshold2),
            blur=safe_get(panel.blur),
            # HSV
            h_range=(safe_get(panel.h_min), safe_get(panel.h_max)),
            s_range=(safe_get(panel.s_min), safe_get(panel.s_max)),
            v_range=(safe_get(panel.v_min), safe_get(panel.v_max)),
            # Morphology
            open_k=safe_get(panel.open_k),
            close_k=safe_get(panel.close_k),
            erode_k=safe_get(panel.erode_k),
            dilate_k=safe_get(panel.dilate_k),
            # Contour filters
            contour_area_min=float(safe_get(panel.contour_area_min, default=10)),
            contour_area_max=float(safe_get(panel.contour_area_max, default=1000000)),
            contour_circ_min=float(safe_get(panel.contour_circ_min, default=0)),
            # Modes
            output_mode=output_mode,
            result_mode=(
                safe_get_data(panel.seg_result_mode_box, "segmentation")
                if hasattr(panel, "seg_result_mode_box")
                else "segmentation"
            ),
            # YOLO
            yolo_model=(
                safe_get_text(panel.yolo_model_path, "yolov8n-seg.pt")
                if hasattr(panel, "yolo_model_path")
                else "yolov8n-seg.pt"
            ),
            yolo_confidence=(
                safe_get(panel.yolo_confidence, default=0.5)
                if hasattr(panel, "yolo_confidence")
                else 0.5
            ),
            yolo_pick_strategy=(
                panel.yolo_pick_strategy.currentText()
                if hasattr(panel, "yolo_pick_strategy")
                else "all"
            ),
            yolo_classes=yolo_classes,
            # GrabCut
            grabcut_iterations=(
                safe_get(panel.gc_iters, default=5) if hasattr(panel, "gc_iters") else 5
            ),
            # Superpixels
            superpixel_region_size=(
                safe_get(panel.sp_region, default=20)
                if hasattr(panel, "sp_region")
                else 20
            ),
            superpixel_ruler=(
                float(safe_get(panel.sp_ruler, default=10))
                if hasattr(panel, "sp_ruler")
                else 10.0
            ),
            # KMeans
            kmeans_clusters=(
                safe_get(panel.kmeans_k, default=3) if hasattr(panel, "kmeans_k") else 3
            ),
            # Hough Lines
            hough_line_min_length=(
                safe_get(panel.hough_min_len, default=20)
                if hasattr(panel, "hough_min_len")
                else 20
            ),
            hough_line_max_gap=(
                safe_get(panel.hough_max_gap, default=10)
                if hasattr(panel, "hough_max_gap")
                else 10
            ),
            # Hough Circles
            hough_circle_dp=(
                float(safe_get(panel.hough_dp, default=1))
                if hasattr(panel, "hough_dp")
                else 1.0
            ),
            hough_circle_min_dist=(
                safe_get(panel.hough_min_dist, default=20)
                if hasattr(panel, "hough_min_dist")
                else 20
            ),
            # Connected Components
            components_area_min=(
                safe_get(panel.cc_area_min, default=10)
                if hasattr(panel, "cc_area_min")
                else 10
            ),
            components_area_max=(
                safe_get(panel.cc_area_max, default=1000000)
                if hasattr(panel, "cc_area_max")
                else 1000000
            ),
        )


@dataclass
class Region:
    id: str
    kind: str
    rgba: np.ndarray


@dataclass
class RegionView:
    id: str
    region_id: str
    format: str
    image_path: str
    created_at: datetime = field(default_factory=datetime.now)


_regions: Dict[str, Region] = {}
_views_by_image: Dict[str, RegionView] = {}


def register_region_with_view(
    rgba: np.ndarray, fmt: str, image_path: str
) -> RegionView:
    region_id = str(uuid.uuid4())
    region = Region(id=region_id, kind="segment", rgba=rgba.copy())
    _regions[region_id] = region
    view_id = str(uuid.uuid4())
    view = RegionView(
        id=view_id, region_id=region_id, format=fmt or "auto", image_path=image_path
    )
    _views_by_image[image_path] = view
    return view


def find_view_by_image_path(image_path: str) -> Optional[RegionView]:
    return _views_by_image.get(image_path)


def get_region_for_view(view: RegionView) -> Optional[Region]:
    return _regions.get(view.region_id)


def register_region_from_image_file(
    image_path: str, kind: str = "element_view"
) -> Optional[RegionView]:
    try:
        import cv2

        from screen_selector.cv.image_artifacts.reader import read_cv_image

        img = read_cv_image(image_path)
        if img is None:
            return None
        if img.ndim == 2:
            h, w = img.shape[:2]
            gray = img
            alpha = np.full((h, w), 255, dtype=gray.dtype)
            rgba = cv2.merge([gray, gray, gray, alpha])
        elif img.ndim == 3 and img.shape[2] == 3:
            h, w = img.shape[:2]
            b, g, r = cv2.split(img)
            alpha = np.full((h, w), 255, dtype=b.dtype)
            rgba = cv2.merge([r, g, b, alpha])
        elif img.ndim == 3 and img.shape[2] == 4:
            b, g, r, a = cv2.split(img)
            rgba = cv2.merge([r, g, b, a])
        else:
            return None
        view = register_region_with_view(rgba, "auto", image_path)
        region = _regions.get(view.region_id)
        if region is not None:
            region.kind = kind
        return view
    except Exception:
        return None


def register_region_from_image_file_with_id(
    image_path: str, region_id: str, kind: str = "element_view"
) -> Optional[RegionView]:
    try:
        import cv2

        from screen_selector.cv.image_artifacts.reader import read_cv_image

        img = read_cv_image(image_path)
        if img is None:
            return None
        if img.ndim == 2:
            h, w = img.shape[:2]
            gray = img
            alpha = np.full((h, w), 255, dtype=gray.dtype)
            rgba = cv2.merge([gray, gray, gray, alpha])
        elif img.ndim == 3 and img.shape[2] == 3:
            h, w = img.shape[:2]
            b, g, r = cv2.split(img)
            alpha = np.full((h, w), 255, dtype=b.dtype)
            rgba = cv2.merge([r, g, b, alpha])
        elif img.ndim == 3 and img.shape[2] == 4:
            b, g, r, a = cv2.split(img)
            rgba = cv2.merge([r, g, b, a])
        else:
            return None
        return register_region_payload_with_id(rgba, region_id, image_path, kind)
    except Exception:
        return None


def register_region_payload_with_id(
    rgba: np.ndarray, region_id: str, image_path: str, kind: str = "element_view",
) -> RegionView:
    """Publish already decoded pixels; validation precedes every cache change."""
    if not isinstance(region_id, str) or not region_id.strip() or region_id != region_id.strip():
        raise ValueError("Region id must be a non-empty normalized string")
    if not isinstance(image_path, str) or not image_path:
        raise ValueError("Region image path must be a non-empty string")
    if not isinstance(kind, str) or not kind:
        raise ValueError("Region kind must be a non-empty string")
    if (not isinstance(rgba, np.ndarray) or rgba.dtype != np.uint8
            or rgba.ndim != 3 or rgba.shape[2] != 4 or not rgba.shape[0] or not rgba.shape[1]):
        raise ValueError("Region pixels must be a non-empty uint8 RGBA array")
    pixels = rgba.copy()
    view = RegionView(id=str(uuid.uuid4()), region_id=region_id, format="auto", image_path=image_path)
    region = _regions.get(region_id)
    if region is None:
        _regions[region_id] = Region(id=region_id, kind=kind, rgba=pixels)
    else:
        region.kind = kind
        region.rgba = pixels
    _views_by_image[image_path] = view
    return view


def get_region_by_id(region_id: str) -> Optional[Region]:
    return _regions.get(region_id)


def unregister_region(region_id: str) -> bool:
    """
    Removes a Region and all associated Views from the registry.

    Args:
        region_id: ID of the region to remove

    Returns:
        True if the region was found and removed
    """
    if region_id not in _regions:
        return False

    # Remove the region
    del _regions[region_id]

    # Remove all Views associated with this region
    to_remove = [
        path for path, view in _views_by_image.items() if view.region_id == region_id
    ]
    for path in to_remove:
        del _views_by_image[path]

    return True


def unregister_view_by_path(image_path: str) -> bool:
    """
    Removes a View by image path (the region is not removed).

    Args:
        image_path: Path to the image

    Returns:
        True if the view was found and removed
    """
    if image_path in _views_by_image:
        del _views_by_image[image_path]
        return True
    return False


def clear_all_regions() -> int:
    """
    Clears all regions and views (full registry reset).

    Returns:
        Number of removed regions
    """
    count = len(_regions)
    _regions.clear()
    _views_by_image.clear()
    return count


def get_registry_stats() -> Dict[str, int]:
    """
    Returns registry statistics.

    Returns:
        dict with the number of regions and views
    """
    return {
        "regions": len(_regions),
        "views": len(_views_by_image),
    }


SegmentData = ExtractedSegment
