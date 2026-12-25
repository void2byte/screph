"""
Module for cutting out and saving segments.

Contains the logic for extracting a segment from an image by its contour,
creating a PNG with a transparent background and saving it into the results.

Uses services to separate responsibilities:
- SegmentExtractionService: segment extraction
- SegmentPersistenceService: saving to disk
- SegmentUIService: preview generation
- SegmentNotificationService: user notifications
"""

import logging
from typing import Optional, List
import cv2
import numpy as np
from PySide6.QtGui import QPixmap, QImage
from PySide6.QtCore import QCoreApplication, QRectF, Qt, QT_TRANSLATE_NOOP
from screen_selector.selector.application.annotation_requirement_policy import (
    ACTION_ELEMENT_CREATED,
    TARGET_KIND_ELEMENT,
    request_voice_annotation_on_canvas,
)
from screen_selector.selector.domain.models import ScreenElement, ElementType
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.cv.methods.core.output_modes import (
    build_output_preview_bundle,
    normalize_output_modes,
    primary_output_mode,
)
from screen_selector.cv.panel.constants import get_current_algo_mode_key
from screen_selector.cv.processing.image_processor import (
    apply_output_mode_rgba,
)
from screen_selector.cv.utils.source_image_guard import real_source_pixmap
from screen_selector.cv.widgets.overlay import publish_overlay_image

from screen_selector.cv.segmentation.services import (
    SegmentExtractionService,
    SegmentPersistenceService,
    SegmentUIService,
    SegmentNotificationService,
)
from .models import ExtractedSegment
from .models import register_region_with_view

logger = logging.getLogger(__name__)


class SegmentExtractor:
    """
    Extracts segments from the image and saves them as PNG with transparency.

    Uses services to separate responsibilities.
    """

    def __init__(self, panel):
        """
        Args:
            panel: Reference to CVPanel for access to UI and data
        """
        self.panel = panel
        self._extraction_service = SegmentExtractionService()
        self._persistence_service = SegmentPersistenceService()
        self._ui_service = SegmentUIService()
        self._notification_service = SegmentNotificationService()
        self._last_rgba: Optional[np.ndarray] = None
        self._last_element_id: Optional[str] = None

    def _get_active_mode_key(self) -> str:
        return getattr(self.panel, "_full_image_mode", None) or get_current_algo_mode_key(
            self.panel
        )

    def extract_segment(self, contour_idx: int) -> Optional[np.ndarray]:
        """
        Cuts out a segment by contour index.

        Args:
            contour_idx: Contour index in _full_image_contours

        Returns:
            np.ndarray: RGBA image, or None on error
        """
        from ..utils.roi import qimage_to_numpy_bgr

        contours = self.panel._full_image_contours
        if contours is None or contour_idx >= len(contours):
            logger.warning(f"SegmentExtractor: Invalid contour index {contour_idx}")
            return None

        contour = contours[contour_idx]

        # Get the full image
        base = real_source_pixmap(
            self.panel,
            operation="extract_segment",
            show_dialog=True,
        )
        if base is None:
            logger.warning("SegmentExtractor: No image")
            return None

        # Convert to numpy
        qimg = base.toImage()
        full_img_bgr = qimage_to_numpy_bgr(qimg)

        # Create a mask for this contour
        mask = np.zeros(full_img_bgr.shape[:2], dtype=np.uint8)
        cv2.drawContours(mask, [contour], -1, 255, -1)

        # Get the bounding box
        x, y, w, h = cv2.boundingRect(contour)

        # Check the image bounds
        img_h, img_w = full_img_bgr.shape[:2]
        x = max(0, x)
        y = max(0, y)
        # Adjust the width and height so as not to go out of bounds
        w = min(w, img_w - x)
        h = min(h, img_h - y)

        if w <= 0 or h <= 0:
            logger.warning(
                f"SegmentExtractor: Invalid dimensions of segment {contour_idx} ({w}x{h})"
            )
            return None

        # Cut out the region
        roi_bgr = full_img_bgr[y : y + h, x : x + w]
        roi_mask = mask[y : y + h, x : x + w]

        # Create an RGBA image with transparency
        b, g, r = cv2.split(roi_bgr)
        rgba = cv2.merge([r, g, b, roi_mask])

        return rgba

    def extract_and_update_panel(self, contour_idx: int) -> bool:
        """
        Extracts a segment and updates the panel data.

        Args:
            contour_idx: Contour index

        Returns:
            bool: True if successful
        """
        contours = self.panel._full_image_contours
        if contours is None or contour_idx >= len(contours):
            return False

        contour = contours[contour_idx]
        rgba = self.extract_segment(contour_idx)

        if rgba is None:
            return False

        self._last_rgba = rgba

        x, y, w, h = cv2.boundingRect(contour)

        # Update last_mask and last_contours
        roi_mask = rgba[..., 3]  # Alpha channel as a mask
        self.panel.last_mask = roi_mask
        self.panel.last_contours = [
            contour - np.array([x, y])
        ]  # Contour in local coordinates
        self.panel.last_roi_rect = QRectF(x, y, w, h)  # Unify with QRectF
        last_metrics = {"segment_idx": contour_idx, "width": w, "height": h}
        if self._get_active_mode_key() == "Text / OCR":
            try:
                fm = getattr(self.panel, "_full_image_metrics", None) or {}
                ocr_data = fm.get("ocr_data", [])
                if isinstance(ocr_data, list) and contour_idx < len(ocr_data):
                    item = ocr_data[contour_idx] or {}
                    last_metrics["ocr_text"] = str(item.get("text", "")).strip()
                    try:
                        last_metrics["ocr_confidence"] = float(item.get("conf", 0.0))
                    except Exception:
                        last_metrics["ocr_confidence"] = 0.0
                    box = item.get("box")
                    if isinstance(box, (list, tuple)) and len(box) == 4:
                        last_metrics["ocr_box"] = [
                            int(box[0]),
                            int(box[1]),
                            int(box[2]),
                            int(box[3]),
                        ]
            except Exception:
                pass
        self.panel.last_metrics = last_metrics

        # Show the preview
        self._update_preview(rgba)

        # Update the metric
        if self._get_active_mode_key() == "Text / OCR":
            text = ""
            try:
                text = str(self.panel.last_metrics.get("ocr_text", "")).strip()
            except Exception:
                text = ""
            conf = self.panel.last_metrics.get("ocr_confidence", None)
            if text:
                if conf is not None:
                    try:
                        conf_i = int(float(conf))
                    except Exception:
                        conf_i = None
                    if conf_i is not None:
                        self.panel.metrics_label.setText(
                            QCoreApplication.translate('SegmentExtractor', "OCR: {text} ({confidence}%)").format(
                                text=text,
                                confidence=conf_i,
                            )
                        )
                    else:
                        self.panel.metrics_label.setText(
                            QCoreApplication.translate('SegmentExtractor', "OCR: {text}").format(text=text)
                        )
                else:
                    self.panel.metrics_label.setText(
                        QCoreApplication.translate('SegmentExtractor', "OCR: {text}").format(text=text)
                    )
            else:
                self.panel.metrics_label.setText(
                    QCoreApplication.translate('SegmentExtractor', "OCR область #{contour_idx} ({width}x{height} px)").format(
                        contour_idx=contour_idx,
                        width=w,
                        height=h,
                    )
                )
        else:
            self.panel.metrics_label.setText(
                QCoreApplication.translate('SegmentExtractor', "Сегмент #{contour_idx} вырезан ({width}x{height} px)").format(
                    contour_idx=contour_idx,
                    width=w,
                    height=h,
                )
            )

        # Save into the results
        self.save_segment(rgba, contour_idx)

        # Highlight the selected contour
        self.highlight_contour(contour_idx)

        # Emit the signal
        self.panel.result_ready.emit(
            {
                "mask": self.panel.last_mask,
                "contours": self.panel.last_contours,
                "segment_idx": contour_idx,
            }
        )

        # Create an element on the canvas and in the graph so that behavior matches a regular ROI
        try:
            gm = getattr(self.panel.mw, "selection_manager", None)
            canvas = getattr(self.panel.mw, "canvas_controller", None)
            elem_id = None
            elem = None
            if gm is not None:
                try:
                    # Get the geometry mode (frame or contour)
                    geometry_mode = "rect"  # By default
                    if hasattr(self.panel, "segment_geometry_box"):
                        try:
                            geometry_mode = (
                                self.panel.segment_geometry_box.currentData() or "rect"
                            )
                        except Exception:
                            pass

                    name = "CVSegment"
                    if self._get_active_mode_key() == "Text / OCR":
                        name = "OCRWord"

                    if geometry_mode == "polygon":
                        # Contour mode (lasso) — use the contour points
                        approx = cv2.approxPolyDP(contour, 2.0, True)
                        pts = [(int(p[0][0]), int(p[0][1])) for p in approx]

                        if len(pts) >= 3:
                            xs = [px for px, py in pts]
                            ys = [py for px, py in pts]
                            elem = ScreenElement(
                                x1=min(xs),
                                y1=min(ys),
                                x2=max(xs),
                                y2=max(ys),
                                name=name,
                                element_type=ElementType.GENERIC,
                            )
                            setattr(elem, "geometry_type", "polygon")
                            setattr(elem, "geometry_data", pts)
                            logger.debug(
                                "SegmentExtractor: Created a polygon element with %d points",
                                len(pts),
                            )
                        else:
                            # Fall back to rect if there are too few points
                            elem = ScreenElement(
                                x1=int(x),
                                y1=int(y),
                                x2=int(x + w),
                                y2=int(y + h),
                                name=name,
                                element_type=ElementType.GENERIC,
                            )
                    else:
                        # Frame mode — bounding box
                        elem = ScreenElement(
                            x1=int(x),
                            y1=int(y),
                            x2=int(x + w),
                            y2=int(y + h),
                            name=name,
                            element_type=ElementType.GENERIC,
                        )
                    if self._get_active_mode_key() == "Text / OCR":
                        try:
                            text = str(
                                self.panel.last_metrics.get("ocr_text", "")
                            ).strip()
                            if text:
                                setattr(elem, "ocr_text", text)
                        except Exception:
                            pass
                        try:
                            conf = self.panel.last_metrics.get("ocr_confidence", None)
                            if conf is not None:
                                setattr(elem, "ocr_confidence", conf)
                        except Exception:
                            pass

                    canvas = getattr(self.panel.mw, "canvas_controller", None)
                    create_element = getattr(canvas, "create_element", None)
                    if callable(create_element):
                        # Keep graph registration and canvas-cache registration
                        # inside one project-history mutation.  Calling the
                        # graph manager first would make the history snapshot
                        # start after the element already exists.
                        elem_id = create_element(elem, skip_signal=False)
                    elif canvas is not None:
                        raise RuntimeError(
                            "CanvasController.create_element is required for "
                            "segment promotion."
                        )
                    else:
                        elem_id = gm.add_element(elem)
                    logger.info(
                        "SegmentExtractor: Added ScreenElement (%s) for segment #%s with ID %s",
                        geometry_mode,
                        contour_idx,
                        elem_id,
                    )
                except Exception as e:
                    logger.exception(
                        "SegmentExtractor: Error adding the segment element to GraphManager: %s",
                        e,
                    )
            if elem is not None and elem_id:
                canvas = getattr(self.panel.mw, "canvas_controller", None)
                if canvas is not None:
                    canvas.set_selection_subject(SelectionSubject.element(elem_id))

                # Create the initial view with the RGBA image of the segment
                self._last_element_id = elem_id
                self._create_segment_initial_view(elem, elem_id, rgba)

                try:
                    if hasattr(self.panel.mw, "selection_coordinator"):
                        # Skip add_initial_view — we have already created the view above
                        self.panel.mw.selection_coordinator.info.refresh_element_tree()
                        self.panel.mw.selection_coordinator.info.update_for_new_selection(
                            elem_id
                        )
                        if getattr(self.panel.mw, "project_undo_service", None) is None:
                            self.panel.mw.mark_dirty()
                except Exception as e:
                    logger.exception(
                        "SegmentExtractor: Error updating the info panel for element %s: %s",
                        elem_id,
                        e,
                    )
                try:
                    canvas = getattr(self.panel.mw, "canvas_controller", None)
                    if canvas is not None:
                        requested = request_voice_annotation_on_canvas(
                            canvas,
                            target_id=elem_id,
                            target_kind=TARGET_KIND_ELEMENT,
                            action=ACTION_ELEMENT_CREATED,
                            metadata={"source": "cv_segment_extractor"},
                            logger=logger,
                        )
                        if requested:
                            logger.debug(
                                "SegmentExtractor: Voice annotation start requested for element %s",
                                elem_id,
                            )
                except Exception as e:
                    logger.exception(
                        "SegmentExtractor: Error requesting a voice annotation for element %s: %s",
                        elem_id,
                        e,
                    )
        except Exception as e:
            logger.exception(
                "SegmentExtractor: General error creating the segment element: %s", e
            )
        return True

    def _create_segment_initial_view(self, element, element_id: str, rgba: np.ndarray):
        """
        Creates the initial view for a segment using the RGBA image.

        Args:
            element: ScreenElement object
            element_id: Element ID
            rgba: RGBA image of the segment (numpy array)
        """
        from datetime import datetime
        from screen_selector.selector.domain.models import (
            ImageAnnotationEntry,
        )

        canvas = getattr(self.panel.mw, "canvas_controller", None)
        project_gateway = getattr(canvas, "_project_mutation_gateway", lambda: None)()
        history_boundary = None
        if project_gateway is not None:
            history_boundary = project_gateway.begin_checkpoint()
        history_recorded = False

        try:
            if (
                not hasattr(self.panel.mw, "screenshot_manager")
                or not self.panel.mw.screenshot_manager
            ):
                logger.warning("SegmentExtractor: screenshot_manager is not available")
                return

            mode = "auto"
            try:
                mode = self._get_output_mode()
            except Exception:
                mode = "auto"
            preview_rgba = self._make_preview_rgba(rgba, mode)

            save_path = self.panel.mw.screenshot_manager.save_segment_rgba_view(
                element_id, preview_rgba, filename_prefix="segment_view"
            )

            if save_path:
                view = register_region_with_view(rgba, mode or "auto", save_path)
                new_entry = ImageAnnotationEntry(
                    image_path=save_path,
                    timestamp=datetime.now().isoformat(),
                    annotation="0",
                    region_id=view.region_id,
                )
                element.image_series.append(new_entry)
                try:
                    props = getattr(element, "properties", None)
                    if isinstance(props, dict) and not props.get("primary_region_id"):
                        props["primary_region_id"] = view.region_id
                except Exception:
                    pass
                logger.info(
                    "SegmentExtractor: Initial view created for segment %s: %s",
                    element_id,
                    save_path,
                )
                if project_gateway is not None and history_boundary is not None:
                    history_recorded = bool(
                        project_gateway.record_checkpoint_applied(
                            history_boundary,
                            label=QT_TRANSLATE_NOOP(
                                "HistoryEntry",
                                "Добавить начальный вид CV-сегмента",
                            ),
                        )
                    )
            else:
                logger.warning(
                    "SegmentExtractor: Failed to save the RGBA view for segment %s",
                    element_id,
                )
        except Exception as e:
            if project_gateway is not None and history_boundary is not None:
                try:
                    project_gateway.rollback_checkpoint(history_boundary)
                except Exception:
                    logger.critical(
                        "SegmentExtractor: rollback of the initial segment view was not performed",
                        exc_info=True,
                    )
            logger.exception(
                "SegmentExtractor: Error creating the initial view for segment %s: %s",
                element_id,
                e,
            )

        if project_gateway is None and hasattr(self.panel.mw, "mark_dirty"):
            try:
                self.panel.mw.mark_dirty()
            except Exception:
                logger.debug(
                    "SegmentExtractor: could not mark initial view dirty",
                    exc_info=True,
                )
        elif project_gateway is not None and not history_recorded:
            logger.warning(
                "SegmentExtractor: initial CV view changed the element but was not recorded in project history"
            )

    def _make_preview_rgba(self, rgba: np.ndarray, mode: Optional[str]) -> np.ndarray:
        return apply_output_mode_rgba(rgba, mode)

    def _get_output_modes(self) -> tuple[str, ...]:
        mode_key = self._get_active_mode_key()
        try:
            mpe = getattr(self.panel, "method_params_editor", None)
            if mpe:
                mpe.set_mode(mode_key)
                params = mpe.get_params() or {}
                return normalize_output_modes(params.get("output_mode"))
        except Exception:
            pass
        return ("binary",)

    def _get_output_mode(self) -> str:
        try:
            return primary_output_mode(self._get_output_modes())
        except Exception:
            return "binary"

    def _update_preview(self, rgba: np.ndarray):
        h, w = rgba.shape[:2]
        preview_qimg = None
        try:
            source_bgr = cv2.cvtColor(rgba[:, :, :3], cv2.COLOR_RGB2BGR)
            mask = rgba[:, :, 3] if rgba.ndim == 3 and rgba.shape[2] >= 4 else None
            preview_qimg, _tiles = build_output_preview_bundle(
                source_bgr,
                mask,
                self._get_output_modes(),
            )
        except Exception:
            preview_qimg = None
        if preview_qimg is None:
            mode = self._get_output_mode()
            preview_rgba = self._make_preview_rgba(rgba, mode)
            preview_qimg = QImage(
                preview_rgba.data,
                w,
                h,
                preview_rgba.strides[0],
                QImage.Format.Format_RGBA8888,
            ).copy()
        self.panel.preview.setPixmap(
            QPixmap.fromImage(preview_qimg).scaled(
                self.panel.preview.width() or 400,
                self.panel.preview.height() or 300,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    def save_segment(self, rgba_img: np.ndarray, segment_idx: int) -> Optional[str]:
        try:
            session_id = self.panel.session_id_edit.text() or "cv_session"
            mode = self._get_output_mode()

            contour = None
            contours = getattr(self.panel, "_full_image_contours", None) or []
            if 0 <= int(segment_idx) < len(contours):
                contour = contours[int(segment_idx)]

            if contour is not None:
                x, y, w, h = cv2.boundingRect(contour)
                area = float(cv2.contourArea(contour))
                moments = cv2.moments(contour)
                if moments.get("m00"):
                    cx = int(moments["m10"] / moments["m00"])
                    cy = int(moments["m01"] / moments["m00"])
                else:
                    cx, cy = x + w // 2, y + h // 2
            else:
                h, w = rgba_img.shape[:2]
                x, y = 0, 0
                area = float(np.count_nonzero(rgba_img[:, :, 3])) if rgba_img.ndim == 3 and rgba_img.shape[2] >= 4 else float(w * h)
                cx, cy = w // 2, h // 2
                contour = np.array(
                    [[[0, 0]], [[w, 0]], [[w, h]], [[0, h]]],
                    dtype=np.int32,
                )

            segment = ExtractedSegment(
                contour_idx=int(segment_idx),
                rgba_image=rgba_img,
                bbox=(int(x), int(y), int(w), int(h)),
                area=area,
                center=(int(cx), int(cy)),
                contour=contour,
            )
            filepath = self._persistence_service.save_segment_png(
                segment,
                session_id,
                mode,
            )
            if not filepath:
                return None

            logger.info(f"SegmentExtractor: Segment saved: {filepath}")

            # Show a toast notification
            try:
                self._notification_service.show_segment_saved_toast(
                    self.panel, filepath
                )
            except Exception as e:
                logger.debug(f"SegmentExtractor: Failed to show a toast: {e}")

            return filepath

        except Exception as e:
            logger.error(f"SegmentExtractor: Error saving the segment: {e}")
            # Show a toast with the error
            try:
                self._notification_service.show_extraction_error_toast(
                    self.panel, str(e)[:50]  # Limit the message length
                )
            except Exception:
                pass
            return None

    def highlight_contour(self, contour_idx: int):
        """
        Highlights the selected contour on the overlay.

        Args:
            contour_idx: Index of the contour to highlight
        """
        contours = self.panel._full_image_contours
        if self.panel._full_image_mask is None or contours is None:
            return
        from screen_selector.cv.panel.overlay_selection import (
            render_single_contour,
        )

        render_single_contour(self.panel, contours, contour_idx)

    def highlight_all_contours(self, alpha: int = 100):
        """
        Highlights all contours in different colors.

        Args:
            alpha: Fill opacity (0-255)
        """
        contours = self.panel._full_image_contours
        if self.panel._full_image_mask is None or contours is None:
            return
        from screen_selector.cv.panel.overlay_selection import (
            render_all_contours,
        )

        render_all_contours(self.panel, contours, alpha=alpha)

    def extract_multiple_segments(self, indices: List[int]) -> List[bool]:
        """
        Extracts several segments by a list of indices.

        Args:
            indices: List of contour indices to extract

        Returns:
            List of bool: True for successfully extracted segments
        """
        if not indices:
            return []

        results = []
        for idx in indices:
            try:
                ok = self.extract_and_update_panel(idx)
                results.append(ok)
            except Exception as e:
                logger.exception(
                    "SegmentExtractor: Error extracting segment #%s: %s", idx, e
                )
                results.append(False)

        # After extracting all of them, highlight all the selected ones
        if any(results):
            successful_indices = [idx for idx, ok in zip(indices, results) if ok]
            self.highlight_selected_segments(successful_indices)

        logger.info(
            "SegmentExtractor: Extracted %d/%d segments", sum(results), len(indices)
        )
        return results

    def highlight_selected_segments(
        self, indices: List[int], hover_idx: Optional[int] = None
    ):
        """
        Highlights the selected segments (blue) and the hover segment (green).

        Args:
            indices: List of indices of selected segments
            hover_idx: Index of the segment under the cursor (optional)
        """
        from screen_selector.cv.panel.overlay_selection import (
            render_selected_contours,
        )

        contours = self.panel._full_image_contours
        render_selected_contours(self.panel, contours, indices, hover_idx=hover_idx)

    def reapply_output_mode_for_last_segment(self) -> bool:
        mode_key = self._get_active_mode_key()
        mode = "binary"
        try:
            mpe = getattr(self.panel, "method_params_editor", None)
            if mpe:
                mpe.set_mode(mode_key)
                params = mpe.get_params() or {}
                mode = primary_output_mode(params.get("output_mode"))
        except Exception:
            mode = "binary"
        rgba = self._last_rgba
        need_rebuild_from_source = mode == "cutout"
        if rgba is None or need_rebuild_from_source:
            try:
                base_pixmap = real_source_pixmap(
                    self.panel,
                    operation="reapply_output_mode_for_last_segment",
                    show_dialog=True,
                )
                mask = getattr(self.panel, "last_mask", None)
                rect = getattr(self.panel, "last_roi_rect", None)
                if (
                    base_pixmap is not None
                    and not base_pixmap.isNull()
                    and mask is not None
                    and rect is not None
                ):
                    from ..utils.roi import qimage_to_numpy_bgr

                    qimg = base_pixmap.toImage()
                    full_img_bgr = qimage_to_numpy_bgr(qimg)
                    x = max(0, int(rect.x()))
                    y = max(0, int(rect.y()))
                    w = max(0, int(rect.width()))
                    h = max(0, int(rect.height()))
                    img_h, img_w = full_img_bgr.shape[:2]
                    if w > 0 and h > 0 and x < img_w and y < img_h:
                        w = min(w, img_w - x)
                        h = min(h, img_h - y)
                        roi_bgr = full_img_bgr[y : y + h, x : x + w]
                        if roi_bgr.size and mask.shape[0] == h and mask.shape[1] == w:
                            b, g, r = cv2.split(roi_bgr)
                            rgba = cv2.merge([r, g, b, mask])
                            self._last_rgba = rgba
            except Exception as e:
                logger.exception(
                    "SegmentExtractor: Failed to restore RGBA for reapplying the format: %s",
                    e,
                )
        if rgba is None:
            logger.info(
                "SegmentExtractor: reapply_output_mode_for_last_segment called without available RGBA, doing nothing"
            )
            return False
        try:
            self._update_preview(rgba)
        except Exception as e:
            logger.exception(
                "SegmentExtractor: Error updating the preview for the last segment: %s",
                e,
            )
        segment_idx = None
        try:
            if isinstance(getattr(self.panel, "last_metrics", None), dict):
                segment_idx = self.panel.last_metrics.get("segment_idx")
        except Exception:
            segment_idx = None
        if segment_idx is not None:
            try:
                logger.info(
                    "SegmentExtractor: Resaving segment #%s with the new result format",
                    segment_idx,
                )
                self.save_segment(rgba, int(segment_idx))
            except Exception as e:
                logger.exception(
                    "SegmentExtractor: Error resaving segment #%s: %s",
                    segment_idx,
                    e,
                )
        gm = None
        try:
            gm = getattr(self.panel.mw, "selection_manager", None)
        except Exception:
            gm = None
        element_id = self._last_element_id
        if not element_id:
            logger.info(
                "SegmentExtractor: No selected or last element_id for updating the segment view"
            )
            return True
        try:
            element = gm.get_element_by_id(element_id) if gm is not None else None
        except Exception:
            element = None
        canvas = getattr(self.panel.mw, "canvas_controller", None)
        project_gateway = getattr(canvas, "_project_mutation_gateway", lambda: None)()
        history_boundary = None
        if project_gateway is not None:
            history_boundary = project_gateway.begin_checkpoint()
        if element is None:
            logger.warning(
                "SegmentExtractor: Element %s not found while trying to update the segment view",
                element_id,
            )
            return True
        try:
            if (
                not hasattr(self.panel.mw, "screenshot_manager")
                or not self.panel.mw.screenshot_manager
            ):
                logger.warning(
                    "SegmentExtractor: screenshot_manager is not available when reapplying the result format"
                )
                return True
            mode = self._get_output_mode()
            preview_rgba = self._make_preview_rgba(rgba, mode)
            from datetime import datetime
            from screen_selector.selector.domain.models import (
                ImageAnnotationEntry,
            )

            save_path = self.panel.mw.screenshot_manager.save_segment_rgba_view(
                element_id,
                preview_rgba,
                filename_prefix="segment_view",
            )
            if not save_path:
                logger.warning(
                    "SegmentExtractor: save_segment_rgba_view returned None for element %s",
                    element_id,
                )
                return True
            existing = getattr(element, "image_series", []) or []
            updated = False
            old_paths = []
            for idx, entry in enumerate(list(existing)):
                try:
                    ann = getattr(entry, "annotation", "")
                    path = getattr(entry, "image_path", "")
                except Exception:
                    continue
                if ann == "0" and "segment_view_" in str(path):
                    if not updated:
                        old_paths.append(path)
                        entry.image_path = save_path
                        updated = True
                    else:
                        old_paths.append(path)
                        try:
                            existing.pop(idx)
                        except Exception:
                            pass
            if not updated:
                new_entry = ImageAnnotationEntry(
                    image_path=save_path,
                    timestamp=datetime.now().isoformat(),
                    annotation="0",
                )
                existing.append(new_entry)
            try:
                element.image_series = existing
            except Exception:
                pass
            if project_gateway is not None and history_boundary is not None:
                project_gateway.record_checkpoint_applied(
                    history_boundary,
                    label=QT_TRANSLATE_NOOP("HistoryEntry", "Обновить вид CV-сегмента"),
                )
            try:
                import os

                if project_gateway is None:
                    for p in old_paths:
                        try:
                            if p and os.path.exists(p):
                                os.remove(p)
                        except Exception:
                            pass
            except Exception:
                pass
            logger.info(
                "SegmentExtractor: View of segment %s updated for result format '%s': %s",
                element_id,
                mode,
                save_path,
            )
            if hasattr(self.panel.mw, "selection_coordinator"):
                try:
                    self.panel.mw.selection_coordinator.info.refresh_element_tree()
                    subject = getattr(
                        getattr(self.panel.mw, "canvas_controller", None),
                        "selection_subject",
                        None,
                    )
                    selected_id = getattr(subject, "id", None)
                    if selected_id:
                        self.panel.mw.selection_coordinator.info.update_for_new_selection(
                            selected_id
                        )
                except Exception:
                    pass
                if getattr(self.panel.mw, "project_undo_service", None) is None:
                    self.panel.mw.mark_dirty()
        except Exception as e:
            if project_gateway is not None and history_boundary is not None:
                try:
                    project_gateway.rollback_checkpoint(history_boundary)
                except Exception:
                    logger.critical(
                        "SegmentExtractor: rollback of the segment view update was not performed",
                        exc_info=True,
                    )
            logger.exception(
                "SegmentExtractor: Error updating the view of segment %s: %s",
                element_id,
                e,
            )
        return True


def update_suggested_roi_overlay(panel):
    base = real_source_pixmap(
        panel,
        operation="update_suggested_roi_overlay",
        check_selected_area=False,
    )
    if base is None:
        return
    if not panel.show_overlay_chk.isChecked():
        from screen_selector.cv.widgets.overlay import (
            clear_overlay as cv_clear_overlay,
        )

        cv_clear_overlay(panel)
        return
    contours = getattr(panel, "_full_image_contours", None)
    if not contours:
        from screen_selector.cv.widgets.overlay import (
            clear_overlay as cv_clear_overlay,
        )

        cv_clear_overlay(panel)
        return
    h = base.height()
    w = base.width()
    alpha = int(panel.alpha_slider.value())
    hover_idx = getattr(panel, "_hover_suggested_idx", None)
    geometry_mode = "rect"
    if hasattr(panel, "segment_geometry_box"):
        try:
            geometry_mode = panel.segment_geometry_box.currentData() or "rect"
        except Exception:
            geometry_mode = "rect"
    bboxes = []
    if geometry_mode == "polygon":
        for contour in contours:
            x, y, bw, bh = cv2.boundingRect(contour)
            bboxes.append((x, y, bw, bh))
        qimg = SegmentUIService.create_overlay_image(
            width=w,
            height=h,
            contours=contours,
            selected_idx=None,
            hover_idx=hover_idx,
            alpha=alpha,
        )
    else:
        overlay = np.zeros((h, w, 4), dtype=np.uint8)
        b = int(panel.color_b.value())
        g = int(panel.color_g.value())
        r = int(panel.color_r.value())
        stroke = max(1, int(panel.stroke_width.value()))
        for idx, contour in enumerate(contours):
            x, y, bw, bh = cv2.boundingRect(contour)
            bboxes.append((x, y, bw, bh))
            rect_alpha = alpha
            if hover_idx is not None and idx == hover_idx:
                rect_alpha = min(255, alpha + 80)
            cv2.rectangle(
                overlay, (x, y), (x + bw, y + bh), (b, g, r, rect_alpha), thickness=-1
            )
            cv2.rectangle(
                overlay, (x, y), (x + bw, y + bh), (b, g, r, 255), thickness=stroke
            )
        qimg = QImage(
            overlay.data, w, h, overlay.strides[0], QImage.Format.Format_RGBA8888
        )
    panel._suggested_roi_bboxes = bboxes
    publish_overlay_image(panel, qimg.copy())
