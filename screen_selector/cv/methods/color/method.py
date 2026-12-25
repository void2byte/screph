from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from vision.cv_algorithms.frame_operations import hsv_mask

from typing import Any, Dict, Tuple

import numpy as np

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


class ColorCVMethod(ImageToMaskMethod, MorphologyMixin, ContoursFiltersMixin, OutputModePreviewMixin):
    name = "Color"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Color (HSV)")
    step_type = "hsv_mask"
    supports_headless = True
    category = "color"
    presentation_support = "exact_mask"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("h_min", QCoreApplication.translate("CVParameterLabels", "H min"), "int", 0, 0, 180, 1),
            ParamDef("h_max", QCoreApplication.translate("CVParameterLabels", "H max"), "int", 180, 0, 180, 1),
            ParamDef("s_min", QCoreApplication.translate("CVParameterLabels", "S min"), "int", 0, 0, 255, 1),
            ParamDef("s_max", QCoreApplication.translate("CVParameterLabels", "S max"), "int", 255, 0, 255, 1),
            ParamDef("v_min", QCoreApplication.translate("CVParameterLabels", "V min"), "int", 0, 0, 255, 1),
            ParamDef("v_max", QCoreApplication.translate("CVParameterLabels", "V max"), "int", 255, 0, 255, 1),
            *morphology_params(),
            *contour_filter_params(),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(
        self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False
    ) -> CVResult:
        result = hsv_mask(roi_img, params)
        preview = numpy_mask_to_qimage(result["mask"])
        preview = self._finalize_preview(roi_img, result["mask"], preview, params)
        return CVResult(**result, preview_qimg=preview)

    def run_as_step(
        self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None
    ) -> CVResult:
        return CVResult(**hsv_mask(img, params))
