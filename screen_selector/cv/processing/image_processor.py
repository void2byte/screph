"""
Image processing for the processing workspace.

Contains:
- ImageProcessor: owner of the full mask cache for segment selection
- format_metrics_label: formatting of algorithm metrics
"""

import logging
from dataclasses import dataclass
from typing import Optional, List
import cv2
import numpy as np
from PySide6.QtCore import QCoreApplication

logger = logging.getLogger(__name__)


class ImageProcessor:
    """
    Handles the logic of applying algorithms to images.

    Stores the full mask and contours for a separate explicit segment selection.
    A repeated Apply is published only by the owner of the CV jobs.
    """

    def __init__(self, panel):
        """
        Args:
            panel: Reference to CVPanel for access to data and UI
        """
        self.panel = panel

    def clear_data(self):
        """Clears the saved full mask data."""
        self.panel._full_image_mask = None
        self.panel._full_image_contours = None
        self.panel._full_image_mode = None

    def has_full_mask(self) -> bool:
        """Checks whether a saved full mask exists."""
        return self.panel._full_image_mask is not None

    def store_full_mask(self, mask: np.ndarray, contours: List, mode: str):
        """
        Saves the full mask for explicit segment selection.

        Args:
            mask: Mask of the whole image
            contours: Contours
            mode: Algorithm mode name
        """
        self.panel._full_image_mask = mask.copy() if mask is not None else None
        self.panel._full_image_contours = contours
        self.panel._full_image_mode = mode
        logger.info(f"ImageProcessor: Full mask saved for mode '{mode}'")


def format_metrics_label(panel, mode: str) -> str:
    """
    Formats the metrics label for the given mode.

    Args:
        panel: CVPanel
        mode: Algorithm mode name

    Returns:
        Formatted metrics string
    """
    metrics = panel.last_metrics or {}
    label = ""

    if mode == "Edges":
        label = QCoreApplication.translate('ImageProcessor', "Edges: {edges}; Contours: {contours}").format(
            edges=int(metrics.get("edges_count", 0)),
            contours=int(metrics.get("contours_count", 0)),
        )
    elif mode == "Color":
        label = QCoreApplication.translate('ImageProcessor', "Mask: {mask}; Contours: {contours}").format(
            mask=int(metrics.get("mask_pixels", 0)),
            contours=int(metrics.get("contours_count", 0)),
        )
    elif mode in ("Seg-GrabCut", "Seg-Watershed"):
        label = QCoreApplication.translate('ImageProcessor', "FG px: {fg}; Contours: {contours}").format(
            fg=int(metrics.get("fg_pixels", 0)),
            contours=int(metrics.get("contours_count", 0)),
        )
    elif mode == "Seg-YOLO":
        objects = int(metrics.get("objects", 0))
        classes = int(metrics.get("classes", 0))
        class_names = metrics.get("class_names", [])
        names_str = ", ".join(class_names[:3]) + ("..." if len(class_names) > 3 else "")
        label = QCoreApplication.translate('ImageProcessor', "Objects: {objects}; Classes: {classes}; [{names}]; Contours: {contours}").format(
            objects=objects,
            classes=classes,
            names=names_str,
            contours=int(metrics.get("contours_count", 0)),
        )
    elif mode == "Color-KMeans":
        k = metrics.get("k", metrics.get("cluster_pixels", 0))
        label = QCoreApplication.translate('ImageProcessor', "K={k}; Contours: {contours}").format(
            k=int(k),
            contours=int(metrics.get("contours_count", 0)),
        )
    elif mode == "Hough-Lines":
        label = QCoreApplication.translate('ImageProcessor', "Lines: {lines}; Contours: {contours}").format(
            lines=int(metrics.get("lines", 0)),
            contours=int(metrics.get("contours_count", 0)),
        )
    elif mode == "Hough-Circles":
        label = QCoreApplication.translate('ImageProcessor', "Circles: {circles}; Contours: {contours}").format(
            circles=int(metrics.get("circles", 0)),
            contours=int(metrics.get("contours_count", 0)),
        )
    elif mode == "MSER":
        label = QCoreApplication.translate('ImageProcessor', "Regions: {regions}; Contours: {contours}").format(
            regions=int(metrics.get("regions", 0)),
            contours=int(metrics.get("contours_count", 0)),
        )
    elif mode == "Connected-Components":
        label = QCoreApplication.translate('ImageProcessor', "Components: {components}; Contours: {contours}").format(
            components=int(metrics.get("components", 0)),
            contours=int(metrics.get("contours_count", 0)),
        )
    elif mode == "Contours":
        label = QCoreApplication.translate('ImageProcessor', "Contours: {contours}").format(contours=int(metrics.get("contours_count", 0)))
    elif mode == "Seg-Superpixels":
        label = QCoreApplication.translate('ImageProcessor', "Superpixels: {superpixels}; Contours: {contours}").format(
            superpixels=int(metrics.get("superpixels", 0)),
            contours=int(metrics.get("contours_count", 0)),
        )
    elif mode == "Pipeline":
        err = metrics.get("error", None)
        if err:
            label = QCoreApplication.translate('ImageProcessor', "Pipeline error: {error}").format(error=str(err))
        else:
            warn = metrics.get("warning", None)
            cnt = int(metrics.get("contours_count", 0) or 0)
            steps = metrics.get("pipeline_steps", [])
            total_ms = 0.0
            try:
                for s in steps or []:
                    total_ms += float((s or {}).get("ms", 0.0) or 0.0)
            except Exception:
                total_ms = 0.0
            if metrics.get("runtime") == "advanced_method_flow" and "method_flow_nodes" in metrics:
                label = QCoreApplication.translate(
                    "ImageProcessor", "Узлов в трассе {nodes} · Методов {methods} ({ms} мс) · Контуров {contours}"
                ).format(nodes=metrics["method_flow_nodes"], methods=metrics["method_flow_methods"],
                         ms=int(total_ms), contours=cnt)
                if warn:
                    label += f" · {warn}"
            elif warn:
                label = QCoreApplication.translate('ImageProcessor', "Pipeline: {warning}; Contours: {contours}").format(
                    warning=str(warn),
                    contours=cnt,
                )
            else:
                label = QCoreApplication.translate('ImageProcessor', "Pipeline: steps={steps}; {ms}ms; Contours: {contours}").format(
                    steps=int(len(steps or [])),
                    ms=int(total_ms),
                    contours=cnt,
                )
    else:
        cnt = metrics.get("contours_count", 0)
        if cnt:
            label = QCoreApplication.translate('ImageProcessor', "Contours: {contours}").format(contours=int(cnt))

    return label


@dataclass(frozen=True, slots=True)
class OutputModeImage:
    """Rendered output plus its exact window in the input RGBA image."""

    image: np.ndarray
    source_window_px: tuple[int, int, int, int]


def _alpha_bbox(image: np.ndarray) -> tuple[int, int, int, int]:
    if (
        image is None
        or not isinstance(image, np.ndarray)
        or image.ndim != 3
        or image.shape[2] < 4
    ):
        raise ValueError("RGBA output requires an image with an alpha channel")
    height, width = image.shape[:2]
    alpha = image[:, :, 3]
    ys, xs = np.where(alpha > 0)
    if len(xs) == 0 or len(ys) == 0:
        return 0, 0, int(width), int(height)
    x0 = int(xs.min())
    x1 = int(xs.max()) + 1
    y0 = int(ys.min())
    y1 = int(ys.max()) + 1
    return x0, y0, x1 - x0, y1 - y0


def apply_output_mode_rgba_with_window(
    rgba: np.ndarray,
    mode: Optional[str],
    *,
    crop_to_mask: bool = False,
) -> OutputModeImage:
    """Render one output and retain the crop offset needed for provenance."""

    if rgba is None:
        raise ValueError("RGBA output image is required")
    if not isinstance(rgba, np.ndarray) or rgba.ndim != 3 or rgba.shape[2] != 4:
        raise ValueError("RGBA output image must have shape (height, width, 4)")
    if mode == "binary":
        alpha = rgba[:, :, 3]
        rendered = cv2.merge([alpha, alpha, alpha, alpha])
    elif mode == "grayscale":
        rgb = rgba[:, :, :3]
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        alpha = rgba[:, :, 3]
        rendered = cv2.merge([gray, gray, gray, alpha])
    else:
        rendered = rgba

    height, width = rendered.shape[:2]
    window = (0, 0, int(width), int(height))
    if crop_to_mask:
        window = _alpha_bbox(rendered)
        x, y, crop_width, crop_height = window
        rendered = rendered[y : y + crop_height, x : x + crop_width].copy()
    return OutputModeImage(rendered, window)


def apply_output_mode_rgba(
    rgba: np.ndarray,
    mode: Optional[str],
    *,
    crop_to_mask: bool = False,
) -> np.ndarray:
    if rgba is None:
        return None
    return apply_output_mode_rgba_with_window(
        rgba,
        mode,
        crop_to_mask=crop_to_mask,
    ).image
