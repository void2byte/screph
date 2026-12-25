from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from typing import Any, Dict, Tuple

import numpy as np
from vision.cv_algorithms.contours import ContourFilters, extract_contours
from vision.cv_algorithms.shapes import detect_mser

from ..core.nodes import ImageToMaskMethod
from ..core.mixins import OutputModePreviewMixin
from ..core.schema import ParamDef
from ..core.schema_helpers import defaults_from_schema, output_mode_param
from ..core.types import CVResult
from ...utils.roi import numpy_mask_to_qimage


class MSERCVMethod(ImageToMaskMethod, OutputModePreviewMixin):
    name = "MSER"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "MSER")
    step_type = "mser"
    presentation_support = "exact_mask"
    category = "shapes"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("delta", QCoreApplication.translate("CVParameterLabels", "Delta"), "int", 5, 1, 50, 1),
            ParamDef("min_area", QCoreApplication.translate("CVParameterLabels", "Min area"), "int", 60, 1, 1_000_000, 1),
            ParamDef("max_area", QCoreApplication.translate("CVParameterLabels", "Max area"), "int", 14_400, 1, 1_000_000, 1),
            ParamDef("max_variation", QCoreApplication.translate("CVParameterLabels", "Max variation"), "float", 0.25, 0.0, 1.0, 0.01),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(
        self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False
    ) -> CVResult:
        min_area = int(params.get("min_area", 60) or 60)
        max_area = int(params.get("max_area", 14_400) or 14_400)
        mask, metrics = detect_mser(
            roi_img,
            delta=int(params.get("delta", 5) or 5),
            min_area=min_area,
            max_area=max_area,
            max_variation=float(params.get("max_variation", 0.25) or 0.25),
        )
        contours, stats = extract_contours(
            mask,
            ContourFilters(
                area_min=float(max(1, min_area)),
                area_max=float(max(max(1, min_area), max_area)),
            ),
        )
        preview = numpy_mask_to_qimage(mask)
        preview = self._finalize_preview(roi_img, mask, preview, params)
        m: Dict[str, Any] = {}
        if isinstance(metrics, dict):
            m.update(metrics)
        if isinstance(stats, dict):
            m.update(stats)
        return CVResult(mask=mask, contours=contours, metrics=m, preview_qimg=preview)
