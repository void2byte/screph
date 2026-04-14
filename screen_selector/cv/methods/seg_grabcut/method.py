from __future__ import annotations

from typing import Any, Dict, Tuple

import numpy as np
from vision.cv_algorithms.contours import extract_contours
from vision.cv_algorithms.segmentation import run_grabcut

from ..core.nodes import ImageToMaskMethod
from ..core.mixins import ContoursFiltersMixin, MorphologyMixin, OutputModePreviewMixin
from ..core.schema import ParamDef
from ..core.schema_helpers import (
    contour_filter_params,
    defaults_from_schema,
    morphology_params,
    output_mode_param,
    simple_cut_param,
)
from ..core.types import MethodResult
from ...utils.roi import numpy_mask_to_qimage


class GrabCutCVMethod(ImageToMaskMethod, MorphologyMixin, ContoursFiltersMixin, OutputModePreviewMixin):
    name = "Seg-GrabCut"
    display_name = "Segmentation (GrabCut)"
    step_type = "grabcut"
    category = "segmentation"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("iterations", "Iterations", "int", 5, 1, 20, 1),
            ParamDef("rect_margin_pct", "Rect margin %", "float", 10.0, 0.0, 45.0, 1.0),
            *morphology_params(),
            *contour_filter_params(),
            simple_cut_param(False),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(
        self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False
    ) -> MethodResult:
        mask, metrics = run_grabcut(
            roi_img,
            iterations=int(params.get("iterations", 5) or 5),
            rect_margin_pct=float(params.get("rect_margin_pct", 10.0) or 10.0),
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
        return MethodResult(mask=mask, contours=contours, metrics=m, preview_qimg=preview)
