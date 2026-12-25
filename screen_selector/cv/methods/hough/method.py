from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from typing import Any, Dict, Tuple

import numpy as np
from vision.cv_algorithms.contours import extract_contours
from vision.cv_algorithms.shapes import detect_hough_circles, detect_hough_lines

from ..core.nodes import ImageToMaskMethod
from ..core.mixins import ContoursFiltersMixin, OutputModePreviewMixin
from ..core.schema import ParamDef
from ..core.schema_helpers import (
    contour_filter_params,
    defaults_from_schema,
    output_mode_param,
)
from ..core.types import CVResult
from ...utils.roi import numpy_mask_to_qimage


class HoughLinesCVMethod(ImageToMaskMethod, ContoursFiltersMixin, OutputModePreviewMixin):
    name = "Hough-Lines"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Hough Lines")
    step_type = "hough_lines"
    presentation_support = "exact_mask"
    category = "shapes"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("min_line_length", QCoreApplication.translate("CVParameterLabels", "Min length"), "int", 20, 1, 500, 1),
            ParamDef("max_line_gap", QCoreApplication.translate("CVParameterLabels", "Max gap"), "int", 10, 0, 500, 1),
            *contour_filter_params(),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(
        self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False
    ) -> CVResult:
        mask, metrics = detect_hough_lines(
            roi_img,
            min_line_length=int(params.get("min_line_length", 20) or 20),
            max_line_gap=int(params.get("max_line_gap", 10) or 10),
        )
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


class HoughCirclesCVMethod(ImageToMaskMethod, ContoursFiltersMixin, OutputModePreviewMixin):
    name = "Hough-Circles"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Hough Circles")
    step_type = "hough_circles"
    presentation_support = "exact_mask"
    category = "shapes"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("dp", QCoreApplication.translate("CVParameterLabels", "dp"), "float", 1.2, 0.5, 5.0, 0.1),
            ParamDef("min_dist", QCoreApplication.translate("CVParameterLabels", "min_dist"), "int", 20, 1, 1000, 1),
            ParamDef("param1", QCoreApplication.translate("CVParameterLabels", "param1"), "int", 100, 1, 500, 1),
            ParamDef("param2", QCoreApplication.translate("CVParameterLabels", "param2"), "int", 30, 1, 500, 1),
            ParamDef("min_radius", QCoreApplication.translate("CVParameterLabels", "min_radius"), "int", 5, 0, 1000, 1),
            ParamDef("max_radius", QCoreApplication.translate("CVParameterLabels", "max_radius"), "int", 0, 0, 1000, 1),
            *contour_filter_params(),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(
        self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False
    ) -> CVResult:
        mask, metrics = detect_hough_circles(
            roi_img,
            dp=float(params.get("dp", 1.2) or 1.2),
            min_dist=int(params.get("min_dist", 20) or 20),
            param1=int(params.get("param1", 100) or 100),
            param2=int(params.get("param2", 30) or 30),
            min_radius=int(params.get("min_radius", 5) or 5),
            max_radius=int(params.get("max_radius", 0) or 0),
        )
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
