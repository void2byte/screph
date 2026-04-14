from __future__ import annotations

from typing import Any, Dict, Tuple

import cv2
import numpy as np
from PySide6.QtGui import QImage
from vision.cv_algorithms.contours import ContourFilters, extract_contours
from vision.cv_algorithms.shapes import detect_connected_components

from ..core.nodes import ImageToMaskMethod
from ..core.mixins import OutputModePreviewMixin, ResultModeMixin
from ..core.schema import Choice, ParamDef
from ..core.schema_helpers import defaults_from_schema, output_mode_param, result_mode_param, simple_cut_param
from ..core.types import MethodResult
from ...utils.roi import numpy_mask_to_qimage


class ConnectedComponentsCVMethod(ImageToMaskMethod, ResultModeMixin, OutputModePreviewMixin):
    name = "Connected-Components"
    display_name = "Connected Components"
    step_type = "connected_components"
    category = "shapes"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef(
                "thresh_method",
                "Threshold",
                "choice",
                "otsu",
                choices=(Choice("otsu", "otsu"), Choice("adaptive", "adaptive")),
            ),
            ParamDef("area_min", "Area min", "int", 10, 0, 1_000_000, 1),
            ParamDef("area_max", "Area max", "int", 1_000_000, 0, 1_000_000, 1),
            result_mode_param("segmentation"),
            simple_cut_param(False),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(
        self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False
    ) -> MethodResult:
        thresh_method = str(params.get("thresh_method", "otsu") or "otsu").strip().lower()
        area_min = int(params.get("area_min", 10) or 10)
        area_max = int(params.get("area_max", 1_000_000) or 1_000_000)
        mask, metrics = detect_connected_components(
            roi_img,
            thresh_method=thresh_method,
            area_min=area_min,
            area_max=area_max,
        )
        contours, stats = extract_contours(
            mask,
            ContourFilters(area_min=float(area_min), area_max=float(area_max)),
        )

        result_mode = self._get_result_mode(params)
        preview = None
        if result_mode == "structures":
            try:
                gray = cv2.cvtColor(roi_img, cv2.COLOR_BGR2GRAY)
                if thresh_method == "adaptive":
                    thr = cv2.adaptiveThreshold(
                        gray,
                        255,
                        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                        cv2.THRESH_BINARY,
                        11,
                        2,
                    )
                else:
                    _, thr = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
                num, labels, stats_cc, _ = cv2.connectedComponentsWithStats(thr, connectivity=8)
                h, w = gray.shape[:2]
                color_img = np.zeros((h, w, 3), dtype=np.uint8)
                colors = [
                    (255, 0, 0),
                    (0, 255, 0),
                    (0, 0, 255),
                    (255, 255, 0),
                    (255, 0, 255),
                    (0, 255, 255),
                    (255, 128, 0),
                    (128, 0, 255),
                ]
                for i in range(1, num):
                    area = stats_cc[i, cv2.CC_STAT_AREA]
                    if area < area_min or area > area_max:
                        continue
                    col = colors[i % len(colors)]
                    color_img[labels == i] = col
                color_rgba = cv2.cvtColor(color_img, cv2.COLOR_BGR2BGRA)
                preview = QImage(
                    color_rgba.data,
                    w,
                    h,
                    color_rgba.strides[0],
                    QImage.Format.Format_RGBA8888,
                ).copy()
            except Exception:
                preview = numpy_mask_to_qimage(mask)
        else:
            preview = numpy_mask_to_qimage(mask)

        preview = self._finalize_preview(roi_img, mask, preview, params)
        m: Dict[str, Any] = {}
        if isinstance(metrics, dict):
            m.update(metrics)
        m["thresh_method"] = thresh_method
        if isinstance(stats, dict):
            m.update(stats)
        return MethodResult(mask=mask, contours=contours, metrics=m, preview_qimg=preview)
