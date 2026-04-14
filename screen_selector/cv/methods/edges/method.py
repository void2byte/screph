from __future__ import annotations

from typing import Any, Dict, Tuple

import numpy as np
from vision.cv_algorithms.contours import ContourFilters, extract_contours
from vision.cv_algorithms.edges import CannyParams, run_canny

from ..core.nodes import ImageToMaskMethod
from ..core.mixins import OutputModePreviewMixin
from ..core.schema import ParamDef
from ..core.schema_helpers import defaults_from_schema, output_mode_param, simple_cut_param
from ..core.types import MethodResult
from ...utils.roi import numpy_mask_to_qimage


class EdgesCVMethod(ImageToMaskMethod, OutputModePreviewMixin):
    name = "Edges"
    display_name = "Edges (Canny)"
    step_type = "canny"
    category = "edges"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("threshold1", "Порог 1", "int", 50, 0, 255, 1),
            ParamDef("threshold2", "Порог 2", "int", 150, 0, 255, 1),
            ParamDef("blur", "Blur", "int", 3, 0, 31, 1),
            ParamDef("aperture_size", "Aperture", "int", 3, 3, 7, 2),
            ParamDef("l2gradient", "L2 gradient", "bool", False),
            simple_cut_param(False),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(
        self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False
    ) -> MethodResult:
        edges, m = run_canny(
            roi_img,
            CannyParams(
                int(params.get("threshold1", 50) or 50),
                int(params.get("threshold2", 150) or 150),
                int(params.get("aperture_size", 3) or 3),
                int(params.get("blur", 3) or 3),
                bool(params.get("l2gradient", False)),
            ),
        )
        mask = edges
        contours, stats = extract_contours(mask, ContourFilters(area_min=10))
        preview = numpy_mask_to_qimage(mask)
        preview = self._finalize_preview(roi_img, mask, preview, params)
        metrics: Dict[str, Any] = {}
        if isinstance(m, dict):
            metrics.update(m)
        if isinstance(stats, dict):
            metrics.update(stats)
        return MethodResult(mask=mask, contours=contours, metrics=metrics, preview_qimg=preview)
