from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from vision.cv_algorithms.frame_operations import adaptive_threshold

from typing import Any, Dict, Tuple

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
)
from ..core.types import CVResult
from ...utils.roi import numpy_mask_to_qimage


class AdaptiveThresholdCVMethod(
    ImageToMaskMethod,
    MorphologyMixin,
    ContoursFiltersMixin,
    OutputModePreviewMixin,
):
    """Extraction of objects using an adaptive threshold.

    Pipeline:
        BGR → Gray → cv2.adaptiveThreshold → morphology → contour extraction → mask
    """

    name = "AdaptiveThreshold"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Adaptive Threshold")
    step_type = "adaptive_threshold"
    supports_headless = True
    category = "segmentation"
    presentation_support = "exact_mask"

    # ── Parameters ─────────────────────────────────────────────

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("block_size", QCoreApplication.translate("CVParameterLabels", "Block size"), "int", 11, 3, 99, 2),
            ParamDef("c_value", QCoreApplication.translate("CVParameterLabels", "C"), "int", 2, -50, 50, 1),
            ParamDef(
                "method",
                QCoreApplication.translate("CVParameterLabels", "Method"),
                "choice",
                "gaussian",
                choices=(
                    Choice("gaussian", QCoreApplication.translate("CVParameterLabels", "Gaussian")),
                    Choice("mean", QCoreApplication.translate("CVParameterLabels", "Mean")),
                ),
            ),
            ParamDef("invert", QCoreApplication.translate("CVParameterLabels", "Invert"), "bool", False),
            *morphology_params(),
            *contour_filter_params(),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    # ── Algorithm core ─────────────────────────────────────────

    def _compute(
        self, img: np.ndarray, params: Dict[str, Any]
    ) -> Tuple[np.ndarray, list, Dict[str, Any]]:
        result = adaptive_threshold(img, params)
        return result["mask"], result["contours"], result["metrics"]

    # ── UI mode ────────────────────────────────────────────────

    def run(
        self,
        panel,
        roi_img: np.ndarray,
        params: Dict[str, Any],
        *,
        force_save: bool = False,
    ) -> CVResult:
        mask, contours, metrics = self._compute(roi_img, params)
        preview = numpy_mask_to_qimage(mask)
        preview = self._finalize_preview(roi_img, mask, preview, params)
        return CVResult(
            mask=mask,
            contours=contours,
            metrics=metrics,
            preview_qimg=preview,
        )

    # ── Pipeline mode ──────────────────────────────────────────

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
