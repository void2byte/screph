from __future__ import annotations

from vision.cv_algorithms.frame_operations import contour_filters, output_image
from vision.cv_algorithms.mask_ops import apply_morph

from typing import Any, Dict, Optional

import cv2
import numpy as np
from PySide6.QtGui import QImage

from ...utils.roi import numpy_mask_to_qimage
from .output_modes import (
    build_output_preview_bundle,
    normalize_output_modes,
    primary_output_mode,
)


def _ensure_mask_uint8(mask: Any) -> Optional[np.ndarray]:
    if mask is None:
        return None
    if not isinstance(mask, np.ndarray):
        try:
            mask = np.asarray(mask)
        except Exception:
            return None
    if mask.dtype != np.uint8:
        try:
            mask = mask.astype(np.uint8, copy=False)
        except Exception:
            mask = mask.astype(np.uint8)
    if mask.ndim == 3:
        try:
            mask = cv2.cvtColor(mask, cv2.COLOR_BGR2GRAY)
        except Exception:
            mask = mask[:, :, 0]
    return mask


class OutputModePreviewMixin:
    def _get_output_mode(self, params: Dict[str, Any]) -> Optional[str]:
        return primary_output_mode(params.get("output_mode"))

    def _get_output_modes(self, params: Dict[str, Any]) -> tuple[str, ...]:
        return normalize_output_modes(params.get("output_mode"))

    def _apply_output_mode(
        self,
        roi_img: np.ndarray,
        mask: Optional[np.ndarray],
        preview_qimg: Optional[QImage],
        output_mode: Optional[str],
    ) -> Optional[QImage]:
        if output_mode is None:
            return preview_qimg
        mode = str(output_mode or "").strip()
        if not mode or mode == "auto":
            return preview_qimg
        m = _ensure_mask_uint8(mask)
        if m is None:
            return preview_qimg
        if mode == "binary":
            return numpy_mask_to_qimage(m)
        if mode == "cutout":
            try:
                if roi_img.ndim == 3 and roi_img.shape[2] == 3:
                    b, g, r = cv2.split(roi_img)
                    rgba = cv2.merge([r, g, b, m])
                    h, w = rgba.shape[:2]
                    return QImage(rgba.data, w, h, w * 4, QImage.Format.Format_RGBA8888).copy()
                if roi_img.ndim == 2:
                    gray = roi_img
                    rgba = cv2.merge([gray, gray, gray, m])
                    h, w = rgba.shape[:2]
                    return QImage(rgba.data, w, h, w * 4, QImage.Format.Format_RGBA8888).copy()
            except Exception:
                return preview_qimg
        if mode == "grayscale":
            try:
                if roi_img.ndim == 3 and roi_img.shape[2] == 3:
                    gray = cv2.cvtColor(roi_img, cv2.COLOR_BGR2GRAY)
                else:
                    gray = roi_img
                merged = cv2.merge([gray, gray, gray, m])
                h, w = merged.shape[:2]
                return QImage(merged.data, w, h, w * 4, QImage.Format.Format_RGBA8888).copy()
            except Exception:
                return preview_qimg
        return preview_qimg

    def _build_output_image(
        self,
        roi_img: np.ndarray,
        mask: Optional[np.ndarray],
        params: Dict[str, Any],
    ) -> Optional[np.ndarray]:
        return output_image(roi_img, mask, str(self._get_output_mode(params) or "").strip().lower())

    def _finalize_preview(
        self,
        roi_img: np.ndarray,
        mask: Optional[np.ndarray],
        preview_qimg: Optional[QImage],
        params: Dict[str, Any],
    ) -> Optional[QImage]:
        output_modes = self._get_output_modes(params)
        preview, _tiles = build_output_preview_bundle(
            roi_img,
            mask,
            output_modes,
            fallback_preview=preview_qimg,
        )
        return preview


class MorphologyMixin:
    def _apply_morph_ops(self, params: Dict[str, Any], mask: np.ndarray) -> np.ndarray:
        return apply_morph(mask, params)


class ContoursFiltersMixin:
    def _get_contour_filters(self, params: Dict[str, Any], *, default_area_min: float = 10.0):
        return contour_filters(params, default_area_min)

    def _extract_contours(self, mask: np.ndarray, filters):
        from vision.cv_algorithms.contours import extract_contours

        return extract_contours(mask, filters)


class ResultModeMixin:
    def _get_result_mode(self, params: Dict[str, Any]) -> Optional[str]:
        v = params.get("result_mode")
        return str(v).strip() if v is not None else None
