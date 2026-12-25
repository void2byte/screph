from __future__ import annotations

from PySide6.QtCore import QCoreApplication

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
)
from ..core.types import CVResult
from ...utils.roi import numpy_mask_to_qimage


class SuperpixelsCVMethod(ImageToMaskMethod, ContoursFiltersMixin, OutputModePreviewMixin):
    name = "Seg-Superpixels"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Segmentation (SLIC Superpixels)")
    step_type = "superpixels"
    presentation_support = "exact_mask"
    category = "segmentation"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef(
                "algorithm",
                QCoreApplication.translate("CVParameterLabels", "Algorithm"),
                "choice",
                "SLICO",
                choices=(
                    Choice("SLIC", QCoreApplication.translate("CVParameterLabels", "SLIC")),
                    Choice("SLICO", QCoreApplication.translate("CVParameterLabels", "SLICO")),
                    Choice("MSLIC", QCoreApplication.translate("CVParameterLabels", "MSLIC")),
                ),
            ),
            ParamDef("region_size", QCoreApplication.translate("CVParameterLabels", "Region size"), "int", 30, 5, 200, 1),
            ParamDef("ruler", QCoreApplication.translate("CVParameterLabels", "Ruler"), "float", 10.0, 1.0, 100.0, 1.0),
            ParamDef("iterations", QCoreApplication.translate("CVParameterLabels", "Iterations"), "int", 10, 1, 50, 1),
            ParamDef(
                "pick",
                QCoreApplication.translate("CVParameterLabels", "Pick"),
                "choice",
                "center",
                choices=(Choice("center", QCoreApplication.translate("CVParameterLabels", "center")), Choice("largest", QCoreApplication.translate("CVParameterLabels", "largest"))),
            ),
            *contour_filter_params(),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(
        self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False
    ) -> CVResult:
        algorithm = str(params.get("algorithm", "SLICO") or "SLICO").strip().upper()
        if algorithm not in {"SLIC", "SLICO", "MSLIC"}:
            algorithm = "SLICO"
        pick = str(params.get("pick", "center") or "center").strip().lower()
        if pick not in {"center", "largest"}:
            pick = "center"
        try:
            mask, metrics = run_slic_superpixels(
                roi_img,
                algorithm=algorithm,
                region_size=int(params.get("region_size", 30) or 30),
                ruler=float(params.get("ruler", 10.0) or 10.0),
                iterations=int(params.get("iterations", 10) or 10),
                pick=pick,
            )
        except RuntimeError as exc:
            return CVResult.failure(
                str(exc), code="superpixels_runtime_error", source=self.step_type,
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
        return CVResult(mask=mask, contours=contours, metrics=m, preview_qimg=preview)
