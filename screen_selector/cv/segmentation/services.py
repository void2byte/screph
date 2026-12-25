"""
Services for the segmentation module.

Separation of responsibilities:
- SegmentExtractionService: extracting segments from an image
- SegmentPersistenceService: saving segments to disk
- SegmentUIService: updating the UI (preview, overlay)

This improves testability and reduces coupling to the UI.
"""

import logging
from pathlib import Path
from datetime import datetime
from typing import Optional, List, Tuple
import json
import cv2
import numpy as np
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtCore import QCoreApplication, Qt

from .models import ExtractedSegment
from screen_selector.cv.result_store.contracts import ConfigSnapshot, ResultManifest
from project_core.storage import ArtifactStore
from screen_selector.cv.result_store.paths import get_cv_results_dir
from screen_selector.cv.result_store.store import save_result

logger = logging.getLogger(__name__)


class SegmentExtractionService:
    """
    Service for extracting segments from an image.

    Does not depend on the UI, works only with numpy arrays.
    """

    @staticmethod
    def extract_segment(
        image_bgr: np.ndarray, contour: np.ndarray, contour_idx: int
    ) -> Optional[ExtractedSegment]:
        """
        Extracts a segment by contour.

        Args:
            image_bgr: Source image in BGR format (numpy array)
            contour: Contour to extract (numpy array)
            contour_idx: Contour index (for identification)

        Returns:
            ExtractedSegment, or None on error
        """
        try:
            # Get the bounding box
            x, y, w, h = cv2.boundingRect(contour)

            # Check the image bounds
            img_h, img_w = image_bgr.shape[:2]
            x = max(0, x)
            y = max(0, y)
            w = min(w, img_w - x)
            h = min(h, img_h - y)

            if w <= 0 or h <= 0:
                logger.warning(
                    f"SegmentExtractionService: Invalid size of segment {contour_idx}"
                )
                return None

            # Create a mask for the contour
            contour_mask = np.zeros(image_bgr.shape[:2], dtype=np.uint8)
            cv2.drawContours(contour_mask, [contour], -1, 255, -1)

            # Cut out the region
            roi_bgr = image_bgr[y : y + h, x : x + w].copy()
            roi_mask = contour_mask[y : y + h, x : x + w].copy()

            # Create RGBA (RGB from BGR + Alpha from the mask)
            b, g, r = cv2.split(roi_bgr)
            rgba = cv2.merge([r, g, b, roi_mask])

            # Compute the metrics
            area = cv2.contourArea(contour)
            M = cv2.moments(contour)
            if M["m00"] != 0:
                cx = int(M["m10"] / M["m00"])
                cy = int(M["m01"] / M["m00"])
            else:
                cx, cy = x + w // 2, y + h // 2

            return ExtractedSegment(
                contour_idx=contour_idx,
                rgba_image=rgba,
                bbox=(x, y, w, h),
                area=area,
                center=(cx, cy),
                contour=contour,
            )

        except Exception as e:
            logger.error(
                f"SegmentExtractionService: Error extracting segment {contour_idx}: {e}"
            )
            return None

    @staticmethod
    def extract_multiple_segments(
        image_bgr: np.ndarray,
        contours: List[np.ndarray],
        indices: Optional[List[int]] = None,
    ) -> List[ExtractedSegment]:
        """
        Extracts several segments.

        Args:
            image_bgr: Source image
            contours: List of contours
            indices: Indices of contours to extract (None = all)

        Returns:
            List of ExtractedSegment
        """
        if indices is None:
            indices = list(range(len(contours)))

        results = []
        for idx in indices:
            if idx < len(contours):
                segment = SegmentExtractionService.extract_segment(
                    image_bgr, contours[idx], idx
                )
                if segment:
                    results.append(segment)

        return results


class SegmentPersistenceService:
    """
    Service for saving segments to disk.

    Manages directory creation, PNG saving and updating of the JSON list.
    """

    def __init__(self, base_dir: str | Path | None = None):
        """
        Args:
            base_dir: Base directory for saving results
        """
        self.base_dir = Path(base_dir) if base_dir is not None else get_cv_results_dir()

    def _get_session_dir(self, session_id: str) -> Path:
        return self.base_dir / str(session_id or "cv_session")

    def _get_primary_output_kind(self, output_mode: str) -> str:
        normalized = str(output_mode or "").strip().lower()
        if normalized == "binary":
            return "mask"
        if normalized == "grayscale":
            return "grayscale"
        return "cutout"

    def _get_primary_output_path(self, saved, primary_output_kind: str) -> Optional[str]:
        if primary_output_kind == "mask":
            return str(saved.mask_path) if saved.mask_path is not None else None
        if primary_output_kind == "grayscale":
            return str(saved.grayscale_path) if saved.grayscale_path is not None else None
        return str(saved.cutout_path) if saved.cutout_path is not None else None

    def save_segment_png(
        self, segment: ExtractedSegment, session_id: str, output_mode: str = "cutout"
    ) -> Optional[str]:
        """
        Saves a segment as a PNG file.

        Args:
            segment: Extracted segment
            session_id: Session ID for grouping files
            output_mode: Output mode ('cutout', 'binary', 'grayscale')

        Returns:
            Path to the saved file, or None
        """
        try:
            rgba = segment.rgba_image
            alpha = rgba[:, :, 3] if rgba.ndim == 3 and rgba.shape[2] >= 4 else None
            source_bgr = (
                cv2.cvtColor(rgba[:, :, :3], cv2.COLOR_RGB2BGR)
                if rgba.ndim == 3 and rgba.shape[2] >= 3
                else None
            )
            primary_output_kind = self._get_primary_output_kind(output_mode)
            legacy_snapshot = ConfigSnapshot(
                schema_version=1,
                run_kind="segmentation_export_legacy",
                method_key="Segmentation Segment",
                canonical_params={
                    "segment_output_mode": str(output_mode or "cutout"),
                    "segment_idx": int(segment.contour_idx),
                },
                reproducibility_status="lineage_unknown",
                metadata={
                    "reproducibility_reason": (
                        "segment export consumes an already extracted contour and has no full upstream recipe"
                    )
                },
            ).to_dict()
            saved = save_result(
                session_id,
                {
                    "x": int(segment.x),
                    "y": int(segment.y),
                    "w": int(segment.width),
                    "h": int(segment.height),
                    "source_image_id": "segment_extractor",
                },
                {
                    "type": "segment_export",
                    "mode_key": "Segmentation Segment",
                    "segment_output_mode": str(output_mode or "cutout"),
                    "segment_idx": int(segment.contour_idx),
                },
                alpha,
                [segment.contour] if segment.contour is not None else None,
                {
                    "segment_idx": int(segment.contour_idx),
                    "width": int(segment.width),
                    "height": int(segment.height),
                    "bbox": list(segment.bbox),
                    "area": float(segment.area),
                    "center": list(segment.center),
                    "output_mode": str(output_mode or "cutout"),
                },
                source_image=source_bgr,
                config_snapshot=legacy_snapshot,
                primary_output_kind=primary_output_kind,
                producer="segmentation",
                session_dir=self._get_session_dir(session_id),
            )

            primary_path = self._get_primary_output_path(saved, primary_output_kind)
            if not primary_path:
                primary_path = str(saved.meta_path)
            segment.saved_path = primary_path
            logger.info(f"SegmentPersistenceService: Saved {primary_path}")
            return primary_path

        except Exception as e:
            logger.error(f"SegmentPersistenceService: Save error: {e}")
            return None

    def get_segments_list(self, session_id: str) -> List[dict]:
        """
        Returns the list of saved segments for a session.

        Args:
            session_id: Session ID

        Returns:
            List of dictionaries with segment metadata
        """
        session_dir = self._get_session_dir(session_id)
        try:
            manifest_path = session_dir / "manifests" / "result_manifest.json"
            if manifest_path.exists():
                store = ArtifactStore(session_dir)
                manifest = ResultManifest.from_dict(
                    json.loads(manifest_path.read_text(encoding="utf-8"))
                )
                results: List[dict] = []
                for run in manifest.cv_runs:
                    if str(run.method_key or "").strip() != "Segmentation Segment":
                        continue
                    metrics = {}
                    if run.metrics_ref:
                        try:
                            loaded = store.load_json(run.metrics_ref)
                            if isinstance(loaded, dict):
                                metrics = loaded
                        except Exception:
                            metrics = {}
                    primary_kind = str(run.outputs.primary_output_kind or "").strip() or "cutout"
                    output_assets = list(getattr(run.outputs, "assets", []) or [])
                    primary_ref = ""
                    for asset in output_assets:
                        if str(getattr(asset, "kind", "") or "").strip() == primary_kind:
                            primary_ref = str(getattr(asset, "artifact_ref", "") or "")
                            break
                    if not primary_ref:
                        for candidate in ("cutout", "mask", "grayscale"):
                            for asset in output_assets:
                                if str(getattr(asset, "kind", "") or "").strip() == candidate:
                                    primary_ref = str(getattr(asset, "artifact_ref", "") or "")
                                    primary_kind = candidate
                                    break
                            if primary_ref:
                                break
                    primary_path = (
                        str(store.resolve_ref(primary_ref))
                        if primary_ref
                        else ""
                    )
                    results.append(
                        {
                            "filename": Path(primary_path).name if primary_path else "",
                            "path": primary_path,
                            "segment_idx": int(
                                metrics.get("segment_idx", -1)
                                if metrics.get("segment_idx", -1) is not None
                                else -1
                            ),
                            "timestamp": str(run.created_at or ""),
                            "size": [
                                int(metrics.get("width", 0) or 0),
                                int(metrics.get("height", 0) or 0),
                            ],
                            "bbox": list(metrics.get("bbox", []) or []),
                            "area": float(metrics.get("area", 0.0) or 0.0),
                            "center": list(metrics.get("center", []) or []),
                            "output_kind": primary_kind,
                            "cv_run_id": str(run.run_id or ""),
                        }
                    )
                return results
        except Exception as e:
            logger.warning(f"SegmentPersistenceService: Error reading the list: {e}")
        return []


class SegmentUIService:
    """
    Service for UI operations on segments.

    Creates a QImage for the preview, generates the overlay, etc.
    """

    @staticmethod
    def create_preview_qimage(
        rgba: np.ndarray, output_mode: str = "cutout"
    ) -> Optional[QImage]:
        """
        Creates a QImage for the segment preview.

        Args:
            rgba: RGBA image (numpy array)
            output_mode: Output mode ('cutout', 'binary', 'grayscale')

        Returns:
            QImage, or None on error
        """
        try:
            h, w = rgba.shape[:2]

            if output_mode == "binary":
                # Binary mask
                alpha = rgba[:, :, 3]
                img = cv2.cvtColor(alpha, cv2.COLOR_GRAY2BGRA)
                return QImage(
                    img.data, w, h, img.strides[0], QImage.Format.Format_RGBA8888
                ).copy()

            elif output_mode == "grayscale":
                # Grayscale with transparency
                rgb = rgba[:, :, :3]
                gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
                alpha = rgba[:, :, 3]
                merged = cv2.merge([gray, gray, gray, alpha])
                return QImage(
                    merged.data, w, h, merged.strides[0], QImage.Format.Format_RGBA8888
                ).copy()

            else:
                # Cutout — full-color RGBA
                return QImage(
                    rgba.data, w, h, w * 4, QImage.Format.Format_RGBA8888
                ).copy()

        except Exception as e:
            logger.error(f"SegmentUIService: Error creating the preview: {e}")
            return None

    @staticmethod
    def create_overlay_image(
        width: int,
        height: int,
        contours: List[np.ndarray],
        selected_idx: Optional[int] = None,
        hover_idx: Optional[int] = None,
        alpha: int = 100,
        colors: Optional[List[Tuple[int, int, int]]] = None,
    ) -> QImage:
        """
        Creates an overlay image with highlighted contours.

        Args:
            width, height: Image dimensions
            contours: List of contours
            selected_idx: Index of the selected contour (bright highlight)
            hover_idx: Index of the contour under the cursor (medium highlight)
            alpha: Base fill opacity (0-255)
            colors: Custom colors for the contours

        Returns:
            QImage with the overlay
        """
        overlay = np.zeros((height, width, 4), dtype=np.uint8)

        # Default colors
        if colors is None:
            colors = [
                (255, 0, 0),  # Red
                (0, 255, 0),  # Green
                (0, 0, 255),  # Blue
                (255, 255, 0),  # Yellow
                (255, 0, 255),  # Magenta
                (0, 255, 255),  # Cyan
                (255, 128, 0),  # Orange
                (128, 0, 255),  # Purple
            ]

        for idx, contour in enumerate(contours):
            color = colors[idx % len(colors)]
            fill_alpha = alpha
            stroke_width = 1
            stroke_alpha = 255

            # The selected contour is the brightest
            if selected_idx is not None and idx == selected_idx:
                fill_alpha = min(255, alpha + 100)
                stroke_width = 3
                # Yellow outline for the selected one
                cv2.drawContours(overlay, [contour], -1, (*color, fill_alpha), -1)
                cv2.drawContours(
                    overlay, [contour], -1, (255, 255, 0, 255), stroke_width
                )
            # Hover — medium highlight
            elif hover_idx is not None and idx == hover_idx:
                fill_alpha = min(255, alpha + 50)
                stroke_width = 2
                cv2.drawContours(overlay, [contour], -1, (*color, fill_alpha), -1)
                cv2.drawContours(
                    overlay, [contour], -1, (*color, stroke_alpha), stroke_width
                )
            # Regular contour
            else:
                cv2.drawContours(overlay, [contour], -1, (*color, fill_alpha), -1)
                cv2.drawContours(
                    overlay, [contour], -1, (*color, stroke_alpha), stroke_width
                )

        return QImage(
            overlay.data,
            width,
            height,
            overlay.strides[0],
            QImage.Format.Format_RGBA8888,
        ).copy()

    @staticmethod
    def create_single_contour_overlay(
        width: int,
        height: int,
        contour: np.ndarray,
        fill_color: Tuple[int, int, int] = (0, 255, 0),
        fill_alpha: int = 180,
        stroke_color: Tuple[int, int, int] = (255, 255, 0),
        stroke_width: int = 2,
    ) -> QImage:
        """
        Creates an overlay with a single selected contour.

        Args:
            width, height: Image dimensions
            contour: Contour
            fill_color: BGR fill color
            fill_alpha: Fill opacity
            stroke_color: BGR outline color
            stroke_width: Outline width

        Returns:
            QImage with the overlay
        """
        overlay = np.zeros((height, width, 4), dtype=np.uint8)

        # Fill
        cv2.drawContours(overlay, [contour], -1, (*fill_color, fill_alpha), -1)
        # Outline
        cv2.drawContours(overlay, [contour], -1, (*stroke_color, 255), stroke_width)

        return QImage(
            overlay.data,
            width,
            height,
            overlay.strides[0],
            QImage.Format.Format_RGBA8888,
        ).copy()


class SegmentNotificationService:
    """
    Service for user notifications about segments.
    """

    @staticmethod
    def show_segment_saved_toast(parent_widget, filepath: str, duration_ms: int = 3000):
        """
        Shows a toast notification that a segment was saved.

        Args:
            parent_widget: Parent widget used for positioning
            filepath: Path to the saved file
            duration_ms: Display duration (ms)
        """
        from PySide6.QtWidgets import QLabel
        from PySide6.QtCore import QTimer

        try:
            toast = QLabel(parent_widget)

            # Shorten the path for display
            short_path = Path(filepath).name
            toast.setText(
                QCoreApplication.translate('SegmentServices', "Сегмент сохранён: {path}").format(path=short_path)
            )

            toast.setStyleSheet("""
                QLabel {
                    background-color: rgba(76, 175, 80, 230);
                    color: white;
                    padding: 10px 20px;
                    border-radius: 8px;
                    font-weight: bold;
                    font-size: 12px;
                }
            """)
            toast.adjustSize()

            # Position at the bottom of the parent
            parent_rect = parent_widget.rect()
            toast.move(
                (parent_rect.width() - toast.width()) // 2,
                parent_rect.height() - toast.height() - 20,
            )
            toast.show()
            toast.raise_()

            # Automatic closing
            QTimer.singleShot(duration_ms, toast.deleteLater)

        except Exception as e:
            logger.warning(f"SegmentNotificationService: Error showing a toast: {e}")

    @staticmethod
    def show_extraction_error_toast(
        parent_widget, error_msg: str, duration_ms: int = 4000
    ):
        """Shows a toast with an error."""
        from PySide6.QtWidgets import QLabel
        from PySide6.QtCore import QTimer

        try:
            toast = QLabel(parent_widget)
            toast.setText(QCoreApplication.translate('SegmentServices', "Ошибка: {error}").format(error=error_msg))

            toast.setStyleSheet("""
                QLabel {
                    background-color: rgba(244, 67, 54, 230);
                    color: white;
                    padding: 10px 20px;
                    border-radius: 8px;
                    font-weight: bold;
                    font-size: 12px;
                }
            """)
            toast.adjustSize()

            parent_rect = parent_widget.rect()
            toast.move(
                (parent_rect.width() - toast.width()) // 2,
                parent_rect.height() - toast.height() - 20,
            )
            toast.show()
            toast.raise_()

            QTimer.singleShot(duration_ms, toast.deleteLater)

        except Exception as e:
            logger.warning(f"SegmentNotificationService: Error showing a toast: {e}")
