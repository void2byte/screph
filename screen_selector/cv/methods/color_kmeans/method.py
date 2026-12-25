from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from typing import Any, Dict, Tuple

import numpy as np
from vision.cv_algorithms.color import mask_kmeans
from vision.cv_algorithms.contours import extract_contours

from ..core.nodes import ImageToMaskMethod
from ..core.mixins import ContoursFiltersMixin, MorphologyMixin, OutputModePreviewMixin
from ..core.schema import Choice, ParamDef
from ..core.schema_helpers import (
    contour_filter_params,
    defaults_from_schema,
    morphology_params,
    output_mode_param,
)
from ..core.types import CVResult
from ...utils.roi import numpy_mask_to_qimage


class ColorKMeansCVMethod(ImageToMaskMethod, MorphologyMixin, ContoursFiltersMixin, OutputModePreviewMixin):
    name = "Color-KMeans"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Color Mask (KMeans)")
    step_type = "kmeans_mask"
    presentation_support = "exact_mask"
    category = "color"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("k", QCoreApplication.translate("CVParameterLabels", "K"), "int", 3, 2, 20, 1),
            ParamDef(
                "space",
                QCoreApplication.translate("CVParameterLabels", "Space"),
                "choice",
                "HSV",
                choices=(Choice("HSV", QCoreApplication.translate("CVParameterLabels", "HSV")), Choice("BGR", QCoreApplication.translate("CVParameterLabels", "BGR"))),
            ),
            ParamDef(
                "pick",
                QCoreApplication.translate("CVParameterLabels", "Pick"),
                "choice",
                "center",
                choices=(Choice("center", QCoreApplication.translate("CVParameterLabels", "center")), Choice("largest", QCoreApplication.translate("CVParameterLabels", "largest"))),
            ),
            *morphology_params(),
            *contour_filter_params(),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(
        self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False
    ) -> CVResult:
        space = str(params.get("space", "HSV") or "HSV").strip().upper()
        if space not in {"HSV", "BGR"}:
            space = "HSV"
        pick = str(params.get("pick", "center") or "center").strip().lower()
        if pick not in {"center", "largest"}:
            pick = "center"
        mask, m = mask_kmeans(
            roi_img,
            k=int(params.get("k", 3) or 3),
            space=space,
            pick=pick,
        )
        mask = self._apply_morph_ops(params, mask)
        filters = self._get_contour_filters(params, default_area_min=0.0)
        contours, stats = extract_contours(mask, filters)
        preview = numpy_mask_to_qimage(mask)
        preview = self._finalize_preview(roi_img, mask, preview, params)
        metrics: Dict[str, Any] = {}
        if isinstance(m, dict):
            metrics.update(m)
        metrics["space"] = space
        metrics["pick"] = pick
        if isinstance(stats, dict):
            metrics.update(stats)
        return CVResult(mask=mask, contours=contours, metrics=metrics, preview_qimg=preview)
