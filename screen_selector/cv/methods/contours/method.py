from __future__ import annotations

from typing import Any, Dict, Tuple

import cv2
import numpy as np
from vision.cv_algorithms.contours import ContourFilters, extract_contours, find_contours_on_image

from ..core.nodes import ImageToContoursMethod
from ..core.mixins import OutputModePreviewMixin, ResultModeMixin
from ..core.schema import ParamDef
from ..core.schema_helpers import (
    contour_filter_params,
    defaults_from_schema,
    output_mode_param,
    result_mode_param,
    simple_cut_param,
)
from ..core.types import CVResult, MethodResult
from ...utils.roi import numpy_mask_to_qimage


class ContoursCVMethod(ImageToContoursMethod, ResultModeMixin, OutputModePreviewMixin):
    name = "Contours"
    display_name = "Contours"
    step_type = "contours_detect"
    category = "shapes"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("threshold1", "Порог 1", "int", 50, 0, 255, 1),
            ParamDef("threshold2", "Порог 2", "int", 150, 0, 255, 1),
            ParamDef("blur", "Blur", "int", 3, 0, 31, 1),
            ParamDef("aperture_size", "Aperture", "int", 3, 3, 7, 2),
            ParamDef("l2gradient", "L2 gradient", "bool", False),
            *contour_filter_params(),
            result_mode_param("segmentation"),
            simple_cut_param(False),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(
        self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False
    ) -> MethodResult:
        filters = ContourFilters(
            area_min=float(params.get("contour_area_min", 0.0) or 0.0),
            area_max=float(params.get("contour_area_max", 999999.0) or 999999.0),
            circularity_min=float(params.get("contour_circ_min", 0.0) or 0.0),
        )
        mask, metrics = find_contours_on_image(
            roi_img,
            threshold1=int(params.get("threshold1", 50) or 50),
            threshold2=int(params.get("threshold2", 150) or 150),
            blur_size=int(params.get("blur", 3) or 3),
            aperture_size=int(params.get("aperture_size", 3) or 3),
            l2gradient=bool(params.get("l2gradient", False)),
            filters=filters,
        )
        contours, stats = extract_contours(mask, filters)
        result_mode = self._get_result_mode(params)
        if result_mode == "structures":
            try:
                edges = cv2.Canny(mask, 50, 150)
                preview = numpy_mask_to_qimage(edges)
            except Exception:
                preview = numpy_mask_to_qimage(mask)
        else:
            preview = numpy_mask_to_qimage(mask)
        preview = self._finalize_preview(roi_img, mask, preview, params)
        m: Dict[str, Any] = {}
        if isinstance(metrics, dict):
            m.update(metrics)
        if isinstance(stats, dict):
            m.update(stats)
        return MethodResult(mask=mask, contours=contours, metrics=m, preview_qimg=preview)

    def run_as_step(
        self,
        img: np.ndarray,
        params: Dict[str, Any],
        state: Dict[str, Any],
        *,
        panel=None,
    ) -> CVResult:
        """Pipeline version: computes both the mask and the filtered contours."""
        # Legacy aliases should be normalized before runtime reaches this method.
        area_min = float(params.get("contour_area_min", 0.0) or 0.0)
        area_max = float(params.get("contour_area_max", 999999.0) or 999999.0)
        circ_min = float(params.get("contour_circ_min", 0.0) or 0.0)
        filters = ContourFilters(
            area_min=area_min, area_max=area_max, circularity_min=circ_min
        )
        blur = int(params.get("blur", 3) or 0)
        if blur > 0 and blur % 2 == 0:
            blur += 1
        mask, metrics = find_contours_on_image(
            img,
            threshold1=int(params.get("threshold1", 50) or 0),
            threshold2=int(params.get("threshold2", 150) or 0),
            blur_size=blur,
            aperture_size=int(params.get("aperture_size", 3) or 3),
            l2gradient=bool(params.get("l2gradient", False)),
            filters=filters,
        )
        contours, stats = extract_contours(mask, filters)
        m: Dict[str, Any] = {}
        if isinstance(metrics, dict):
            m.update(metrics)
        if isinstance(stats, dict):
            m.update(stats)
        return CVResult(mask=mask, contours=contours, metrics=m)
