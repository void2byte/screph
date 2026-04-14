from __future__ import annotations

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


def _odd_kernel_size(v: int) -> int:
    k = max(1, int(v))
    return k + 1 if k % 2 == 0 else k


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

    def _simple_cut_enabled(self, params: Dict[str, Any]) -> bool:
        return bool(params.get("simple_cut", False))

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

    def _apply_simple_cut(
        self, roi_img: np.ndarray, mask: Optional[np.ndarray], preview_qimg: Optional[QImage]
    ) -> Optional[QImage]:
        m = _ensure_mask_uint8(mask)
        if m is None:
            return preview_qimg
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
        return preview_qimg

    def _build_output_image(
        self,
        roi_img: np.ndarray,
        mask: Optional[np.ndarray],
        params: Dict[str, Any],
    ) -> Optional[np.ndarray]:
        if roi_img is None or not isinstance(roi_img, np.ndarray) or roi_img.size == 0:
            return None
        mode = str(self._get_output_mode(params) or "").strip().lower()
        if mode not in {"cutout", "grayscale", "binary"}:
            return None

        m = _ensure_mask_uint8(mask)
        if m is None:
            return None

        try:
            if mode == "binary":
                if roi_img.ndim == 2:
                    return m.copy()
                return cv2.cvtColor(m, cv2.COLOR_GRAY2BGR)

            if roi_img.ndim == 2:
                source_gray = roi_img
                source_bgr = cv2.cvtColor(source_gray, cv2.COLOR_GRAY2BGR)
            elif roi_img.ndim == 3 and roi_img.shape[2] == 3:
                source_bgr = roi_img
                source_gray = cv2.cvtColor(roi_img, cv2.COLOR_BGR2GRAY)
            elif roi_img.ndim == 3 and roi_img.shape[2] == 4:
                source_bgr = cv2.cvtColor(roi_img, cv2.COLOR_BGRA2BGR)
                source_gray = cv2.cvtColor(source_bgr, cv2.COLOR_BGR2GRAY)
            else:
                return None

            if mode == "cutout":
                masked = np.zeros_like(source_bgr)
                masked[m > 0] = source_bgr[m > 0]
                return masked

            if mode == "grayscale":
                gray_masked = np.zeros_like(source_gray)
                gray_masked[m > 0] = source_gray[m > 0]
                return cv2.cvtColor(gray_masked, cv2.COLOR_GRAY2BGR)
        except Exception:
            return None
        return None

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
        out = mask
        open_k = int(params.get("open_k", 0) or 0)
        close_k = int(params.get("close_k", 0) or 0)
        erode_k = int(params.get("erode_k", 0) or 0)
        dilate_k = int(params.get("dilate_k", 0) or 0)
        if open_k and open_k > 0:
            k = _odd_kernel_size(open_k)
            out = cv2.morphologyEx(
                out, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
            )
        if close_k and close_k > 0:
            k = _odd_kernel_size(close_k)
            out = cv2.morphologyEx(
                out, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
            )
        if erode_k and erode_k > 0:
            k = _odd_kernel_size(erode_k)
            out = cv2.erode(out, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
        if dilate_k and dilate_k > 0:
            k = _odd_kernel_size(dilate_k)
            out = cv2.dilate(out, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
        return out


class ContoursFiltersMixin:
    def _get_contour_filters(self, params: Dict[str, Any], *, default_area_min: float = 10.0):
        area_min = float(params.get("contour_area_min", default_area_min) or default_area_min)
        area_max = float(params.get("contour_area_max", 999999.0) or 999999.0)
        circ_min = float(params.get("contour_circ_min", 0.0) or 0.0)
        from vision.cv_algorithms.contours import ContourFilters

        return ContourFilters(area_min=area_min, area_max=area_max, circularity_min=circ_min)

    def _extract_contours(self, mask: np.ndarray, filters):
        from vision.cv_algorithms.contours import extract_contours

        return extract_contours(mask, filters)


class ResultModeMixin:
    def _get_result_mode(self, params: Dict[str, Any]) -> Optional[str]:
        v = params.get("result_mode")
        return str(v).strip() if v is not None else None
