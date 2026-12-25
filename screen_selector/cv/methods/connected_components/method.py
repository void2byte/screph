from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from typing import Any, Dict, Tuple

import cv2
import numpy as np
from PySide6.QtGui import QImage
from vision.cv_algorithms.components import analyze_binary_components
from vision.cv_algorithms.contours import ContourFilters, extract_contours
from vision.cv_algorithms.shapes import analyze_connected_components_image

from ..core.nodes import ImageToMaskMethod
from ..core.mixins import OutputModePreviewMixin, ResultModeMixin
from ..core.schema import Choice, ParamDef
from ..core.schema_helpers import defaults_from_schema, output_mode_param, result_mode_param
from ..core.types import (
    CVDataKind,
    CVExecutionContext,
    CVExecutionMode,
    CVFrame,
    CVInputPort,
    CVResult,
    CVResultStatus,
)
from ...utils.roi import numpy_mask_to_qimage


class ConnectedComponentsCVMethod(ImageToMaskMethod, ResultModeMixin, OutputModePreviewMixin):
    name = "Connected-Components"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Connected Components")
    step_type = "connected_components"
    category = "shapes"
    presentation_support = "exact_mask"
    input_ports = (
        CVInputPort("image", CVDataKind.IMAGE, "Image"),
        CVInputPort("mask", CVDataKind.MASK, "Mask", optional=True),
    )

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef(
                "thresh_method",
                QCoreApplication.translate("CVParameterLabels", "Threshold"),
                "choice",
                "otsu",
                choices=(Choice("otsu", QCoreApplication.translate("CVParameterLabels", "otsu")), Choice("adaptive", QCoreApplication.translate("CVParameterLabels", "adaptive"))),
            ),
            ParamDef(
                "area_min",
                QCoreApplication.translate("CVParameterLabels", "Area min"),
                "int",
                10,
                0,
                1_000_000,
                1,
                scrub_scale="log",
                log_floor=1.0,
            ),
            ParamDef(
                "area_max",
                QCoreApplication.translate("CVParameterLabels", "Area max"),
                "int",
                1_000_000,
                1,
                1_000_000,
                1,
                scrub_scale="log",
                log_floor=1.0,
            ),
            result_mode_param("segmentation"),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(
        self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False
    ) -> CVResult:
        thresh_method = str(params.get("thresh_method", "otsu") or "otsu").strip().lower()
        area_min, area_max, error = self._resolve_area_limits(params)
        if error:
            return self._configuration_error(error, code="invalid_component_area_limits")
        try:
            analysis = analyze_connected_components_image(
                roi_img,
                thresh_method=thresh_method,
                area_min=area_min,
                area_max=area_max,
            )
        except (TypeError, ValueError) as exc:
            return self._configuration_error(str(exc), code="invalid_component_configuration")
        return self._build_result(roi_img, analysis, params, thresh_method=thresh_method)

    def run_as_step(
        self,
        img: np.ndarray,
        params: Dict[str, Any],
        state: Dict[str, Any],
        *,
        panel=None,
    ) -> CVResult:
        supplied_mask = (state or {}).get("mask")
        if supplied_mask is None:
            return self.run(panel, img, params)

        if not isinstance(supplied_mask, np.ndarray):
            return self._configuration_error(
                "Connected Components mask input must be a numpy array.",
                code="invalid_component_mask",
            )
        if not isinstance(img, np.ndarray) or img.ndim < 2 or supplied_mask.shape[:2] != img.shape[:2]:
            image_shape = getattr(img, "shape", None)
            mask_shape = supplied_mask.shape
            return self._configuration_error(
                "Connected Components mask dimensions must match the current image "
                f"(image={image_shape}, mask={mask_shape}).",
                code="component_mask_geometry_mismatch",
            )

        area_min, area_max, error = self._resolve_area_limits(params)
        if error:
            return self._configuration_error(error, code="invalid_component_area_limits")
        try:
            analysis = analyze_binary_components(
                supplied_mask,
                source_image=img,
                connectivity=8,
                area_min=area_min,
                area_max=area_max,
            )
        except (TypeError, ValueError) as exc:
            return self._configuration_error(
                f"Invalid Connected Components mask: {exc}",
                code="invalid_component_mask",
            )
        return self._build_result(img, analysis, params, input_mode="mask")

    def run_node_result(
        self,
        frame: CVFrame,
        params: Dict[str, Any],
        *,
        context: CVExecutionContext | None = None,
    ) -> CVResult:
        ctx = context or CVExecutionContext()
        connected_inputs = dict(ctx.connected_inputs or {})
        if (
            ctx.mode == CVExecutionMode.PIPELINE
            and "mask" in connected_inputs
            and connected_inputs.get("mask") is None
        ):
            return self._configuration_error(
                "Connected Components received an empty connected mask input.",
                code="empty_component_mask_input",
            )
        return super().run_node_result(frame, params, context=ctx)

    @staticmethod
    def _resolve_area_limits(params: Dict[str, Any]) -> tuple[int, int, str]:
        try:
            area_min = int(params.get("area_min", 10))
            area_max = int(params.get("area_max", 1_000_000))
        except (TypeError, ValueError, OverflowError):
            return 0, 0, "Connected Components area limits must be integers."
        # Zero means no minimum-area cutoff. Since each component contains at
        # least one foreground pixel, the primitive's valid lower bound of 1
        # has the same effect and leaves the authored value unchanged.
        if area_min < 0:
            return area_min, area_max, "Connected Components area_min cannot be negative."
        area_min = max(1, area_min)
        if area_max < area_min:
            return area_min, area_max, (
                "Connected Components requires 1 <= area_min <= area_max; "
                f"received area_min={area_min}, area_max={area_max}."
            )
        return area_min, area_max, ""

    def _build_result(
        self,
        roi_img: np.ndarray,
        analysis,
        params: Dict[str, Any],
        *,
        thresh_method: str | None = None,
        input_mode: str = "image",
    ) -> CVResult:
        mask = analysis.filtered_mask
        # Area limits have already been applied to foreground pixel counts.
        # Applying them again to polygon area would drop accepted components
        # (for example a 6x6 region has 36 pixels but a contour area of 25).
        contours, stats = extract_contours(
            mask,
            ContourFilters(area_min=0.0, area_max=float("inf")),
        )

        result_mode = self._get_result_mode(params)
        preview = None
        if result_mode == "structures":
            try:
                labels = analysis.labels
                h, w = labels.shape[:2]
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
                for record in analysis.evidence:
                    if not bool(record.get("accepted")):
                        continue
                    label = int(record["label"])
                    color_img[labels == label] = colors[label % len(colors)]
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
        m: Dict[str, Any] = dict(stats) if isinstance(stats, dict) else {}
        m["components"] = float(analysis.accepted_count)
        m["input_mode"] = input_mode
        if thresh_method is not None:
            m["thresh_method"] = thresh_method
        return CVResult(mask=mask, contours=contours, metrics=m, preview_qimg=preview)

    def _configuration_error(self, message: str, *, code: str) -> CVResult:
        return CVResult.failure(
            message,
            status=CVResultStatus.USER_CONFIG_ERROR,
            code=code,
            source=self.step_type,
        )
