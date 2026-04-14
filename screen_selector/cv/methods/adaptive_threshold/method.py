from __future__ import annotations

from typing import Any, Dict, Tuple

import cv2
import numpy as np

from ..core.nodes import ImageToMaskMethod
from ..core.mixins import (
    ContoursFiltersMixin,
    MorphologyMixin,
    OutputModePreviewMixin,
)
from ..core.schema import Choice, ParamDef
from ..core.schema_helpers import (
    contour_filter_params,
    defaults_from_schema,
    morphology_params,
    output_mode_param,
    simple_cut_param,
)
from ..core.types import CVResult, MethodResult
from ...utils.roi import numpy_mask_to_qimage


class AdaptiveThresholdCVMethod(
    ImageToMaskMethod,
    MorphologyMixin,
    ContoursFiltersMixin,
    OutputModePreviewMixin,
):
    """Выделение объектов через адаптивный порог.

    Pipeline:
        BGR → Gray → cv2.adaptiveThreshold → morphology → contour extraction → mask
    """

    name = "AdaptiveThreshold"
    display_name = "Adaptive Threshold"
    step_type = "adaptive_threshold"
    category = "segmentation"

    # ── Параметры ──────────────────────────────────────────────

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("block_size", "Block size", "int", 11, 3, 99, 2),
            ParamDef("c_value", "C", "int", 2, -50, 50, 1),
            ParamDef(
                "method",
                "Method",
                "choice",
                "gaussian",
                choices=(
                    Choice("gaussian", "Gaussian"),
                    Choice("mean", "Mean"),
                ),
            ),
            ParamDef("invert", "Invert", "bool", False),
            *morphology_params(),
            *contour_filter_params(),
            simple_cut_param(False),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    # ── Ядро алгоритма ─────────────────────────────────────────

    def _compute(
        self, img: np.ndarray, params: Dict[str, Any]
    ) -> Tuple[np.ndarray, list, Dict[str, Any]]:
        """Запуск adaptive threshold → morphology → contours.

        Возвращает (mask, contours, metrics).
        """
        # 1. Grayscale
        if img.ndim == 3:
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        else:
            gray = img.copy()

        # 2. Параметры
        block_size = int(params.get("block_size", 11) or 11)
        if block_size < 3:
            block_size = 3
        if block_size % 2 == 0:
            block_size += 1

        c_value = int(params.get("c_value", 2) or 2)

        method_name = str(params.get("method", "gaussian") or "gaussian").strip()
        adaptive_method = (
            cv2.ADAPTIVE_THRESH_GAUSSIAN_C
            if method_name == "gaussian"
            else cv2.ADAPTIVE_THRESH_MEAN_C
        )

        invert = bool(params.get("invert", False))
        thresh_type = cv2.THRESH_BINARY_INV if not invert else cv2.THRESH_BINARY

        # 3. Adaptive threshold
        mask = cv2.adaptiveThreshold(
            gray, 255, adaptive_method, thresh_type, block_size, c_value
        )

        # 4. Морфология
        mask = self._apply_morph_ops(params, mask)

        # 5. Контуры
        filters = self._get_contour_filters(params, default_area_min=10.0)
        contours, stats = self._extract_contours(mask, filters)

        # 6. Метрики
        metrics: Dict[str, Any] = {
            "mask_pixels": int(np.count_nonzero(mask)),
            "block_size": block_size,
            "c_value": c_value,
            "method": method_name,
        }
        if isinstance(stats, dict):
            metrics.update(stats)

        return mask, contours, metrics

    # ── UI-режим ───────────────────────────────────────────────

    def run(
        self,
        panel,
        roi_img: np.ndarray,
        params: Dict[str, Any],
        *,
        force_save: bool = False,
    ) -> MethodResult:
        mask, contours, metrics = self._compute(roi_img, params)
        preview = numpy_mask_to_qimage(mask)
        preview = self._finalize_preview(roi_img, mask, preview, params)
        return MethodResult(
            mask=mask,
            contours=contours,
            metrics=metrics,
            preview_qimg=preview,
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
        mask, contours, metrics = self._compute(img, params)
        return CVResult(mask=mask, contours=contours, metrics=metrics)
