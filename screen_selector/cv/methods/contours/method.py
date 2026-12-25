from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from vision.cv_algorithms.frame_operations import detect_contours

from typing import Any, Dict, Tuple

import numpy as np

from ..core.nodes import ImageToContoursMethod
from ..core.schema import ParamDef
from ..core.schema_helpers import (
    contour_filter_params,
    defaults_from_schema,
)
from ..core.types import CVResult
from ...utils.contour_preview import build_contours_preview_qimage


class ContoursCVMethod(ImageToContoursMethod):
    name = "Contours"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Contours")
    step_type = "contours_detect"
    supports_headless = True
    category = "shapes"
    presentation_support = "exact_contours"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("threshold1", QCoreApplication.translate("CVParameterLabels", "Порог 1"), "int", 50, 0, 255, 1),
            ParamDef("threshold2", QCoreApplication.translate("CVParameterLabels", "Порог 2"), "int", 150, 0, 255, 1),
            ParamDef("blur", QCoreApplication.translate("CVParameterLabels", "Blur"), "int", 3, 0, 31, 1),
            ParamDef("aperture_size", QCoreApplication.translate("CVParameterLabels", "Aperture"), "int", 3, 3, 7, 2),
            ParamDef("l2gradient", QCoreApplication.translate("CVParameterLabels", "L2 gradient"), "bool", False),
            *contour_filter_params(),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(
        self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False
    ) -> CVResult:
        result = detect_contours(roi_img, params, ui=True)
        preview = build_contours_preview_qimage(result["contours"], reference_image=roi_img)
        return CVResult(**result, preview_qimg=preview)

    def run_as_step(
        self,
        img: np.ndarray,
        params: Dict[str, Any],
        state: Dict[str, Any],
        *,
        panel=None,
    ) -> CVResult:
        result = detect_contours(img, params)
        preview = build_contours_preview_qimage(result["contours"], reference_image=img)
        return CVResult(**result, preview_qimg=preview)
