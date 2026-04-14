"""
Base class for SAM-based CV methods.

All three SAM methods (MobileSAM, FastSAM, EfficientSAM) share the same
interface and differ only in ``backend_name``. This mixin provides
common ``run()``, ``run_with_point()``, and ``run_as_step()`` implementations.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Tuple

import cv2
import numpy as np
from PySide6.QtWidgets import QMessageBox

from .nodes import PromptSegmentationMethod
from .mixins import ContoursFiltersMixin, MorphologyMixin, OutputModePreviewMixin
from .schema import ParamDef
from .schema_helpers import (
    contour_filter_params,
    defaults_from_schema,
    morphology_params,
    output_mode_param,
    simple_cut_param,
)
from .types import CVResult, MethodResult
from ...utils.roi import numpy_mask_to_qimage

logger = logging.getLogger(__name__)


class BaseSAMCVMethod(
    PromptSegmentationMethod,
    MorphologyMixin,
    ContoursFiltersMixin,
    OutputModePreviewMixin,
):
    """Общий базовый класс для SAM-методов.

    Подклассы задают только ``name``, ``display_name``, ``step_type``
    и ``backend_name``.
    """

    backend_name: str = ""  # "mobile_sam" | "fast_sam" | "efficient_sam"
    category = "ai"

    # ── Параметры ──────────────────────────────────────────────

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            *morphology_params(),
            *contour_filter_params(),
            simple_cut_param(False),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    # ── Helpers ─────────────────────────────────────────────────

    def _get_backend(self):
        from vision.sam.sam_inference import get_backend

        return get_backend(self.backend_name)

    def _post_process(
        self,
        roi_img: np.ndarray,
        mask: np.ndarray,
        params: Dict[str, Any],
    ) -> Tuple[np.ndarray, list, Dict[str, Any]]:
        """Apply morphology + contour extraction."""
        mask = self._apply_morph_ops(params, mask)
        filters = self._get_contour_filters(params, default_area_min=10.0)
        contours, stats = self._extract_contours(mask, filters)
        metrics: Dict[str, Any] = {
            "mask_pixels": int(np.count_nonzero(mask)),
        }
        if isinstance(stats, dict):
            metrics.update(stats)
        return mask, contours, metrics

    def _handle_import_error(self, panel, error: ImportError) -> MethodResult:
        """Show user-friendly error when dependencies missing."""
        msg = str(error)
        if panel is not None:
            try:
                QMessageBox.warning(
                    panel,
                    panel.tr("Ошибка"),
                    panel.tr(f"Зависимость не установлена:\n{msg}"),
                )
            except Exception:
                pass
        logger.error("SAM import error: %s", msg)
        return MethodResult(mask=None, contours=None, metrics={"error": msg}, preview_qimg=None)

    # ── UI-режим (auto segment ROI) ────────────────────────────

    def run(
        self,
        panel,
        roi_img: np.ndarray,
        params: Dict[str, Any],
        *,
        force_save: bool = False,
    ) -> MethodResult:
        try:
            backend = self._get_backend()
        except ImportError as e:
            return self._handle_import_error(panel, e)

        try:
            raw_mask, raw_contours, raw_metrics = backend.segment_auto(roi_img)
        except Exception as e:
            logger.exception("SAM auto segment failed: %s", e)
            return MethodResult(
                mask=None, contours=None,
                metrics={"error": str(e)}, preview_qimg=None,
            )

        if raw_mask is None:
            return MethodResult(mask=None, contours=None, metrics={}, preview_qimg=None)

        mask, contours, metrics = self._post_process(roi_img, raw_mask, params)
        if raw_metrics:
            metrics.update(raw_metrics)

        preview = numpy_mask_to_qimage(mask)
        preview = self._finalize_preview(roi_img, mask, preview, params)

        return MethodResult(
            mask=mask, contours=contours, metrics=metrics, preview_qimg=preview,
        )

    # ── Point-prompt (click) ───────────────────────────────────

    def run_with_point(
        self,
        panel,
        full_img: np.ndarray,
        point_xy: Tuple[int, int],
        params: Dict[str, Any],
    ) -> MethodResult:
        try:
            backend = self._get_backend()
        except ImportError as e:
            return self._handle_import_error(panel, e)

        try:
            raw_mask, raw_metrics = backend.segment_with_point(full_img, point_xy)
        except Exception as e:
            logger.exception("SAM point segment failed: %s", e)
            return MethodResult(
                mask=None, contours=None,
                metrics={"error": str(e)}, preview_qimg=None,
            )

        if raw_mask is None:
            return MethodResult(mask=None, contours=None, metrics={}, preview_qimg=None)

        mask, contours, metrics = self._post_process(full_img, raw_mask, params)
        if raw_metrics:
            metrics.update(raw_metrics)

        preview = numpy_mask_to_qimage(mask)
        preview = self._finalize_preview(full_img, mask, preview, params)

        return MethodResult(
            mask=mask, contours=contours, metrics=metrics, preview_qimg=preview,
        )

    # ── Pipeline-режим ─────────────────────────────────────────

    def run_as_step(
        self,
        img: np.ndarray,
        params: Dict[str, Any],
        state: Dict[str, Any],
        *,
        panel=None,
    ) -> CVResult:
        try:
            backend = self._get_backend()
        except ImportError as e:
            return CVResult(metrics={"error": str(e)})

        try:
            raw_mask, raw_contours, raw_metrics = backend.segment_auto(img)
        except Exception as e:
            return CVResult(metrics={"error": str(e)})

        if raw_mask is None:
            return CVResult()

        mask, contours, metrics = self._post_process(img, raw_mask, params)
        if raw_metrics:
            metrics.update(raw_metrics)
        return CVResult(mask=mask, contours=contours, metrics=metrics)
