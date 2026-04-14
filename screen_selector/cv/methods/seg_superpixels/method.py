from __future__ import annotations

from typing import Any, Dict, Tuple

import numpy as np
from vision.cv_algorithms.contours import extract_contours
from vision.cv_algorithms.segmentation import run_slic_superpixels

from ..core.nodes import ImageToMaskMethod
from ..core.mixins import ContoursFiltersMixin, OutputModePreviewMixin
from ..core.schema import Choice, ParamDef
from ..core.schema_helpers import (
    contour_filter_params,
    defaults_from_schema,
    output_mode_param,
    simple_cut_param,
)
from ..core.types import MethodResult
from ...utils.roi import numpy_mask_to_qimage


class SuperpixelsCVMethod(ImageToMaskMethod, ContoursFiltersMixin, OutputModePreviewMixin):
    name = "Seg-Superpixels"
    display_name = "Segmentation (SLIC Superpixels)"
    step_type = "superpixels"
    category = "segmentation"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef(
                "algorithm",
                "Algorithm",
                "choice",
                "SLICO",
                choices=(
                    Choice("SLIC", "SLIC"),
                    Choice("SLICO", "SLICO"),
                    Choice("MSLIC", "MSLIC"),
                ),
            ),
            ParamDef("region_size", "Region size", "int", 30, 5, 200, 1),
            ParamDef("ruler", "Ruler", "float", 10.0, 1.0, 100.0, 1.0),
            ParamDef("iterations", "Iterations", "int", 10, 1, 50, 1),
            ParamDef(
                "pick",
                "Pick",
                "choice",
                "center",
                choices=(Choice("center", "center"), Choice("largest", "largest")),
            ),
            *contour_filter_params(),
            simple_cut_param(False),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(
        self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False
    ) -> MethodResult:
        algorithm = str(params.get("algorithm", "SLICO") or "SLICO").strip().upper()
        if algorithm not in {"SLIC", "SLICO", "MSLIC"}:
            algorithm = "SLICO"
        pick = str(params.get("pick", "center") or "center").strip().lower()
        if pick not in {"center", "largest"}:
            pick = "center"
        mask, metrics = run_slic_superpixels(
            roi_img,
            algorithm=algorithm,
            region_size=int(params.get("region_size", 30) or 30),
            ruler=float(params.get("ruler", 10.0) or 10.0),
            iterations=int(params.get("iterations", 10) or 10),
            pick=pick,
        )
        filters = self._get_contour_filters(params, default_area_min=0.0)
        contours, _ = extract_contours(mask, filters)
        preview = numpy_mask_to_qimage(mask)
        preview = self._finalize_preview(roi_img, mask, preview, params)
        m: Dict[str, Any] = {}
        if isinstance(metrics, dict):
            m.update(metrics)
        m["algorithm"] = algorithm
        m["pick"] = pick
        return MethodResult(mask=mask, contours=contours, metrics=m, preview_qimg=preview)
