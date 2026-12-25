from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from typing import Any, Dict, Tuple

import numpy as np
from vision.cv_algorithms.contours import extract_contours
from vision.cv_algorithms.segmentation import run_watershed

from ..core.nodes import ImageToMaskMethod
from ..core.mixins import ContoursFiltersMixin, MorphologyMixin, OutputModePreviewMixin
from ..core.schema import ParamDef
from ..core.schema_helpers import (
    contour_filter_params,
    defaults_from_schema,
    morphology_params,
    output_mode_param,
)
from ..core.types import CVResult
from ...utils.roi import numpy_mask_to_qimage


class WatershedCVMethod(ImageToMaskMethod, MorphologyMixin, ContoursFiltersMixin, OutputModePreviewMixin):
    name = "Seg-Watershed"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Segmentation (Watershed)")
    step_type = "watershed"
    presentation_support = "exact_mask"
    category = "segmentation"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("blur_k", QCoreApplication.translate("CVParameterLabels", "Blur"), "int", 5, 0, 31, 1),
            ParamDef("opening_iterations", QCoreApplication.translate("CVParameterLabels", "Opening"), "int", 1, 0, 10, 1),
            ParamDef("background_iterations", QCoreApplication.translate("CVParameterLabels", "BG dilate"), "int", 2, 0, 10, 1),
            ParamDef("foreground_ratio", QCoreApplication.translate("CVParameterLabels", "FG ratio"), "float", 0.4, 0.05, 0.95, 0.05),
            ParamDef("invert", QCoreApplication.translate("CVParameterLabels", "Invert"), "bool", False),
            *morphology_params(),
            *contour_filter_params(),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(
        self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False
    ) -> CVResult:
        mask, metrics = run_watershed(
            roi_img,
            blur_k=int(params.get("blur_k", 5) or 0),
            opening_iterations=int(params.get("opening_iterations", 1) or 0),
            background_iterations=int(params.get("background_iterations", 2) or 0),
            foreground_ratio=float(params.get("foreground_ratio", 0.4) or 0.4),
            invert=bool(params.get("invert", False)),
        )
        mask = self._apply_morph_ops(params, mask)
        filters = self._get_contour_filters(params, default_area_min=0.0)
        contours, stats = extract_contours(mask, filters)
        preview = numpy_mask_to_qimage(mask)
        preview = self._finalize_preview(roi_img, mask, preview, params)
        m: Dict[str, Any] = {}
        if isinstance(metrics, dict):
            m.update(metrics)
        if isinstance(stats, dict):
            m.update(stats)
        return CVResult(mask=mask, contours=contours, metrics=m, preview_qimg=preview)
