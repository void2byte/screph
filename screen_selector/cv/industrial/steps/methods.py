from __future__ import annotations

from typing import Any, Dict, Tuple

import cv2
import numpy as np
from PySide6.QtCore import QCoreApplication

from ...methods.core.nodes import ImageToImageStep, ImageToMaskMethod, MaskToContoursStep, TypedCVMethod
from ...methods.core.contracts import CVSpatialEffect
from ...methods.core.schema import Choice, ParamDef
from ...methods.core.schema_helpers import defaults_from_schema, output_mode_param
from ...methods.core.spatial import (
    CVSpatialUpdate,
    ensure_spatial_state,
)
from ...methods.core.types import (
    CVDataKind,
    CVInputPort,
    CVNodeFamily,
    CVOutputPort,
    CVResult,
    CVResultStatus,
)
from .contracts import WORLD_UNITS_WHEN_MM
from .value_method import IndustrialMeasurementMethod
from ..measurement_values import measurement_result, connected_envelope, payload_with_decisions


class RoiExtractStep(ImageToImageStep):
    name = "_IndustrialRoiExtract"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "ROI Extract")
    step_type = "roi_extract"
    category = "industrial"
    changes_geometry = True
    spatial_effect = CVSpatialEffect.SCALE_PRESERVING_TRANSFORM

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("x", QCoreApplication.translate("CVParameterLabels", "X"), "int", 0, 0, 100000, 1, suffix=QCoreApplication.translate("CVParameterLabels", " px")),
            ParamDef("y", QCoreApplication.translate("CVParameterLabels", "Y"), "int", 0, 0, 100000, 1, suffix=QCoreApplication.translate("CVParameterLabels", " px")),
            ParamDef("width", QCoreApplication.translate("CVParameterLabels", "Width"), "int", 0, 0, 100000, 1, suffix=QCoreApplication.translate("CVParameterLabels", " px")),
            ParamDef("height", QCoreApplication.translate("CVParameterLabels", "Height"), "int", 0, 0, 100000, 1, suffix=QCoreApplication.translate("CVParameterLabels", " px")),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False) -> CVResult:
        return CVResult()

    def run_as_step(self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None) -> CVResult:
        height, width = img.shape[:2]
        x = int(params.get("x", 0) or 0)
        y = int(params.get("y", 0) or 0)
        w = int(params.get("width", 0) or 0)
        h = int(params.get("height", 0) or 0)
        if w <= 0 or h <= 0:
            return CVResult.failure(
                "roi_extract requires positive width and height.",
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="invalid_action_contract",
                source=self.step_type,
                details={"x": x, "y": y, "width": w, "height": h},
            )
        if x < 0 or y < 0 or x + w > width or y + h > height:
            return CVResult.failure(
                "roi_extract ROI is outside the input image.",
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="invalid_action_contract",
                source=self.step_type,
                details={"image_width": width, "image_height": height, "x": x, "y": y, "width": w, "height": h},
            )
        crop = img[y : y + h, x : x + w].copy()
        spatial_update = CVSpatialUpdate.from_matrix(
            ((1.0, 0.0, -float(x)), (0.0, 1.0, -float(y)), (0.0, 0.0, 1.0)),
            output_shape=crop.shape,
            changes_geometry=True,
            reason="industrial_roi_extract",
        )
        industrial = _industrial_payload(state)
        industrial["roi"] = {
            "x": x,
            "y": y,
            "width": w,
            "height": h,
            "space": "image_px",
        }
        return CVResult(
            image=crop,
            data={"industrial": industrial},
            spatial_update=spatial_update,
        )


class ThresholdMaskStep(ImageToMaskMethod):
    name = "_IndustrialThresholdMask"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Threshold Mask")
    step_type = "threshold_mask"
    category = "industrial"
    pipeline_only = True
    supports_ui = False

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef(
                "method",
                QCoreApplication.translate("CVParameterLabels", "Method"),
                "choice",
                "otsu",
                choices=(
                    Choice("fixed", QCoreApplication.translate("CVParameterLabels", "Fixed")),
                    Choice("otsu", QCoreApplication.translate("CVParameterLabels", "Otsu")),
                    Choice("adaptive_mean", QCoreApplication.translate("CVParameterLabels", "Adaptive mean")),
                    Choice("adaptive_gaussian", QCoreApplication.translate("CVParameterLabels", "Adaptive Gaussian")),
                ),
            ),
            ParamDef("threshold", QCoreApplication.translate("CVParameterLabels", "Threshold"), "int", 127, 0, 255, 1),
            ParamDef("block_size", QCoreApplication.translate("CVParameterLabels", "Block size"), "int", 11, 3, 99, 2),
            ParamDef("c_value", QCoreApplication.translate("CVParameterLabels", "C"), "int", 2, -50, 50, 1),
            ParamDef("invert", QCoreApplication.translate("CVParameterLabels", "Invert"), "bool", False),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False) -> CVResult:
        return self.run_as_step(roi_img, params, {}, panel=panel)

    def run_as_step(self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None) -> CVResult:
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img.copy()
        method = str(params.get("method", "otsu") or "otsu").strip().lower()
        invert = bool(params.get("invert", False))
        threshold_type = cv2.THRESH_BINARY_INV if invert else cv2.THRESH_BINARY
        if method == "fixed":
            # Zero is a valid threshold, not a request for the default.
            raw_threshold = params.get("threshold", 127)
            threshold = int(127 if raw_threshold is None else raw_threshold)
            _used, mask = cv2.threshold(gray, threshold, 255, threshold_type)
        elif method == "otsu":
            _used, mask = cv2.threshold(gray, 0, 255, threshold_type | cv2.THRESH_OTSU)
        elif method in {"adaptive_mean", "adaptive_gaussian"}:
            block_size = _odd_at_least(int(params.get("block_size", 11) or 11), 3)
            adaptive = (
                cv2.ADAPTIVE_THRESH_GAUSSIAN_C
                if method == "adaptive_gaussian"
                else cv2.ADAPTIVE_THRESH_MEAN_C
            )
            # Zero is a valid offset, not a request for the default.
            raw_c_value = params.get("c_value", 2)
            mask = cv2.adaptiveThreshold(
                gray,
                255,
                adaptive,
                threshold_type,
                block_size,
                int(2 if raw_c_value is None else raw_c_value),
            )
        else:
            return CVResult.failure(
                f"Unsupported threshold_mask method: {method!r}.",
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="invalid_action_contract",
                source=self.step_type,
                details={"method": method},
            )
        return CVResult(
            mask=mask,
            metrics={
                "industrial.threshold_mask.method": method,
                "industrial.threshold_mask.mask_pixels": int(np.count_nonzero(mask)),
            },
        )


class FindContoursStep(MaskToContoursStep):
    name = "_IndustrialFindContours"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Find Contours")
    step_type = "find_contours"
    category = "industrial"
    pipeline_only = True
    supports_ui = False

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("area_min", QCoreApplication.translate("CVParameterLabels", "Area min"), "float", 10.0, 0.0, 999999.0, 1.0, scrub_scale="log", log_floor=1.0),
            ParamDef("area_max", QCoreApplication.translate("CVParameterLabels", "Area max"), "float", 999999.0, 0.0, 999999.0, 1.0, scrub_scale="log", log_floor=1.0),
            ParamDef("circularity_min", QCoreApplication.translate("CVParameterLabels", "Circularity min"), "float", 0.0, 0.0, 1.0, 0.01),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False) -> CVResult:
        return CVResult()

    def run_as_step(self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None) -> CVResult:
        mask = state.get("mask")
        if mask is None:
            return CVResult.failure(
                "find_contours requires an existing mask.",
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="industrial_mask_required",
                source=self.step_type,
            )
        mask_u8 = _mask_uint8(mask)
        contours, _hierarchy = cv2.findContours(mask_u8, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        filtered: list[np.ndarray] = []
        area_min = float(params.get("area_min", 10.0) or 0.0)
        area_max = float(params.get("area_max", 999999.0) or 999999.0)
        circularity_min = float(params.get("circularity_min", 0.0) or 0.0)
        for contour in contours:
            area = float(cv2.contourArea(contour))
            if area < area_min or area > area_max:
                continue
            perimeter = float(cv2.arcLength(contour, True))
            circularity = 0.0 if perimeter <= 0.0 else float(4.0 * np.pi * area / (perimeter * perimeter))
            if circularity < circularity_min:
                continue
            filtered.append(contour)
        return CVResult(
            mask=mask_u8,
            contours=filtered,
            metrics={
                "industrial.find_contours.count": len(filtered),
                "contours_count": len(filtered),
            },
        )


class MeasureDistanceStep(IndustrialMeasurementMethod):
    name = "_IndustrialMeasureDistance"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Measure Distance")
    step_type = "measure_distance"
    category = "industrial"
    pipeline_only = True
    supports_ui = False
    node_family = CVNodeFamily.GENERAL
    spatial_input_requirements = WORLD_UNITS_WHEN_MM
    input_ports = (
        CVInputPort("image", CVDataKind.IMAGE, "Image"),
    )
    output_ports = (
        CVOutputPort("values", CVDataKind.VALUES, "Measurement"),
    )

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("x1", QCoreApplication.translate("CVParameterLabels", "X1"), "float", 0.0, -1000000.0, 1000000.0, 0.1),
            ParamDef("y1", QCoreApplication.translate("CVParameterLabels", "Y1"), "float", 0.0, -1000000.0, 1000000.0, 0.1),
            ParamDef("x2", QCoreApplication.translate("CVParameterLabels", "X2"), "float", 0.0, -1000000.0, 1000000.0, 0.1),
            ParamDef("y2", QCoreApplication.translate("CVParameterLabels", "Y2"), "float", 0.0, -1000000.0, 1000000.0, 0.1),
            ParamDef(
                "units",
                QCoreApplication.translate("CVParameterLabels", "Units"),
                "choice",
                "px",
                choices=(Choice("px", QCoreApplication.translate("CVParameterLabels", "px")), Choice("mm", QCoreApplication.translate("CVParameterLabels", "mm"))),
            ),
            ParamDef(
                "mm_per_pixel",
                QCoreApplication.translate("CVParameterLabels", "mm/px"),
                "float",
                0.0,
                0.0,
                100000.0,
                0.001,
                decimals=4,
            ),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(
        self,
        panel,
        roi_img: np.ndarray,
        params: Dict[str, Any],
        *,
        force_save: bool = False,
    ) -> CVResult:
        return CVResult()

    def run_as_step(
        self,
        img: np.ndarray,
        params: Dict[str, Any],
        state: Dict[str, Any],
        *,
        panel=None,
    ) -> CVResult:
        units = str(params.get("units", "px") or "").strip().lower()
        if units not in {"px", "mm"}:
            return CVResult.failure(
                f"measure_distance does not support units {units!r}.",
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="invalid_action_contract",
                source=self.step_type,
            )
        try:
            points_px = np.asarray(
                [
                    [float(params.get("x1", 0.0)), float(params.get("y1", 0.0))],
                    [float(params.get("x2", 0.0)), float(params.get("y2", 0.0))],
                ],
                dtype=np.float64,
            )
        except (TypeError, ValueError) as exc:
            return CVResult.failure(
                f"measure_distance point coordinates are invalid: {exc}",
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="invalid_action_contract",
                source=self.step_type,
            )
        if not np.all(np.isfinite(points_px)):
            return CVResult.failure(
                "measure_distance point coordinates must be finite.",
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="invalid_action_contract",
                source=self.step_type,
            )
        raw_mm_per_pixel = params.get("mm_per_pixel", 0.0)
        try:
            explicit_mm_per_pixel = float(raw_mm_per_pixel)
        except (TypeError, ValueError) as exc:
            return CVResult.failure(
                f"measure_distance mm_per_pixel is invalid: {exc}",
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="invalid_action_contract",
                source=self.step_type,
            )
        if (
            not np.isfinite(explicit_mm_per_pixel)
            or explicit_mm_per_pixel < 0.0
        ):
            return CVResult.failure(
                "measure_distance mm_per_pixel must be finite and non-negative.",
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="invalid_action_contract",
                source=self.step_type,
            )
        height, width = img.shape[:2]
        outside = (
            np.any(points_px[:, 0] < 0.0)
            or np.any(points_px[:, 0] >= float(width))
            or np.any(points_px[:, 1] < 0.0)
            or np.any(points_px[:, 1] >= float(height))
        )
        if outside:
            return CVResult.failure(
                "measure_distance points must be inside the current image.",
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="point_outside_image",
                source=self.step_type,
                details={
                    "image_shape": [int(height), int(width)],
                    "points": points_px.tolist(),
                },
            )

        delta_px = points_px[1] - points_px[0]
        distance_px = float(np.linalg.norm(delta_px))
        mm_per_pixel = _resolve_mm_per_pixel(params, state)
        current_to_world = _resolve_current_to_world(state)
        if units == "mm" and mm_per_pixel <= 0.0 and current_to_world is None:
            return CVResult.failure(
                (
                    "measure_distance requested mm units without mm_per_pixel "
                    "or world_transform."
                ),
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="missing_world_transform",
                source=self.step_type,
            )

        measurement: dict[str, Any] = {
            "measurement_id": "distance_001",
            "kind": "distance",
            "space": "current_px",
            "points_px": {
                "start": {"x": float(points_px[0, 0]), "y": float(points_px[0, 1])},
                "end": {"x": float(points_px[1, 0]), "y": float(points_px[1, 1])},
            },
            "distance_px": distance_px,
        }
        if units == "mm" and current_to_world is not None:
            try:
                points_world = _transform_world_points(
                    points_px,
                    current_to_world,
                )
            except ValueError as exc:
                return CVResult.failure(
                    f"measure_distance could not apply world_transform: {exc}",
                    status=CVResultStatus.USER_CONFIG_ERROR,
                    code="invalid_world_transform",
                    source=self.step_type,
                )
            value = float(np.linalg.norm(points_world[1] - points_world[0]))
            measurement.update(
                {
                    "value": value,
                    "unit": "mm",
                    "measurement_basis": "world_transform",
                    "points_world_mm": {
                        "start": {
                            "x": float(points_world[0, 0]),
                            "y": float(points_world[0, 1]),
                        },
                        "end": {
                            "x": float(points_world[1, 0]),
                            "y": float(points_world[1, 1]),
                        },
                    },
                }
            )
        elif units == "mm":
            value = distance_px * mm_per_pixel
            measurement.update(
                {
                    "value": value,
                    "unit": "mm",
                    "measurement_basis": "mm_per_pixel",
                    "mm_per_pixel": mm_per_pixel,
                }
            )
        else:
            value = distance_px
            measurement.update(
                {
                    "value": value,
                    "unit": "px",
                    "measurement_basis": "pixel_distance",
                }
            )

        return measurement_result(
            state, [measurement], step_type=self.step_type, units=units,
            metrics={
                "industrial.measure_distance.value": value,
                "industrial.measure_distance.units": units,
                "industrial.measure_distance.distance_px": distance_px,
            },
            current_to_world=current_to_world,
        )


class MeasureContourStep(IndustrialMeasurementMethod):
    name = "_IndustrialMeasureContour"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Measure Contour")
    step_type = "measure_contour"
    category = "industrial"
    pipeline_only = True
    supports_ui = False
    node_family = CVNodeFamily.GENERAL
    spatial_input_requirements = WORLD_UNITS_WHEN_MM
    input_ports = (
        CVInputPort("contours", CVDataKind.CONTOURS, "Contours"),
    )
    output_ports = (
        CVOutputPort("values", CVDataKind.VALUES, "Measurements"),
    )

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("units", QCoreApplication.translate("CVParameterLabels", "Units"), "choice", "px", choices=(Choice("px", QCoreApplication.translate("CVParameterLabels", "px")), Choice("mm", QCoreApplication.translate("CVParameterLabels", "mm")))),
            ParamDef("mm_per_pixel", QCoreApplication.translate("CVParameterLabels", "mm/px"), "float", 0.0, 0.0, 100000.0, 0.001, decimals=4),
            ParamDef(
                "selection_policy",
                QCoreApplication.translate("CVParameterLabels", "Selection policy"),
                "choice",
                "single",
                choices=(
                    Choice("single", QCoreApplication.translate("CVParameterLabels", "Require single")),
                    Choice("largest", QCoreApplication.translate("CVParameterLabels", "Largest")),
                    Choice("all", QCoreApplication.translate("CVParameterLabels", "All")),
                ),
            ),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False) -> CVResult:
        return CVResult()

    def run_as_step(self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None) -> CVResult:
        contours = list(state.get("contours") or [])
        selection_policy = str(
            params.get("selection_policy", "single") or ""
        ).strip().lower()
        # Counting all contours accepts an empty result, not a missing input.
        if state.get("contours") is None or (not contours and selection_policy != "all"):
            return CVResult.failure(
                "measure_contour requires contours from a previous industrial step.",
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="industrial_contours_required",
                source=self.step_type,
            )
        if selection_policy not in {"single", "largest", "all"}:
            return CVResult.failure(
                f"measure_contour selection_policy {selection_policy!r} is invalid.",
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="invalid_action_contract",
                source=self.step_type,
            )
        if selection_policy == "single" and len(contours) != 1:
            return CVResult.failure(
                "measure_contour requires an explicit selection policy for multiple contours.",
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="ambiguous_contour_selection",
                source=self.step_type,
                details={"contour_count": len(contours)},
            )
        indexed_contours = list(enumerate(contours))
        if selection_policy == "largest":
            indexed_contours = [
                max(indexed_contours, key=lambda item: cv2.contourArea(item[1]))
            ]
        units = str(params.get("units", "px") or "px").strip().lower()
        if units not in {"px", "mm"}:
            return CVResult.failure(
                f"measure_contour does not support units {units!r}.",
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="invalid_action_contract",
                source=self.step_type,
            )
        mm_per_pixel = _resolve_mm_per_pixel(params, state)
        current_to_world = _resolve_current_to_world(state)
        if units == "mm" and mm_per_pixel <= 0.0 and current_to_world is None:
            return CVResult.failure(
                "measure_contour requested mm units without mm_per_pixel or world_transform.",
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="missing_world_transform",
                source=self.step_type,
            )
        try:
            rows = [
                _measure_contour(
                    contour,
                    index,
                    mm_per_pixel,
                    current_to_world=current_to_world,
                )
                for index, contour in indexed_contours
            ]
        except ValueError as exc:
            return CVResult.failure(
                f"measure_contour could not apply world_transform: {exc}",
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="invalid_world_transform",
                source=self.step_type,
            )
        metrics = {
            "industrial.measure_contour.count": len(rows),
            "industrial.measure_contour.units": units,
        }
        if rows:
            metrics.update({
                "industrial.measure_contour.width_px": rows[0]["width_px"],
                "industrial.measure_contour.height_px": rows[0]["height_px"],
                "industrial.measure_contour.area_px": rows[0]["area_px"],
            })
            if mm_per_pixel > 0.0 or current_to_world is not None:
                metrics["industrial.measure_contour.width_mm"] = rows[0]["width_mm"]
                metrics["industrial.measure_contour.height_mm"] = rows[0]["height_mm"]
        return measurement_result(
            state, rows, step_type=self.step_type, units=units,
            metrics=metrics, current_to_world=current_to_world,
        )


class CheckToleranceStep(IndustrialMeasurementMethod):
    name = "_IndustrialCheckTolerance"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Check Tolerance")
    step_type = "check_tolerance"
    category = "industrial"
    pipeline_only = True
    supports_ui = False
    node_family = CVNodeFamily.GENERAL
    input_ports = (
        CVInputPort("values", CVDataKind.VALUES, "Measurements"),
    )
    output_ports = (
        CVOutputPort("values", CVDataKind.VALUES, "Decision"),
    )

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef(
                "measurement",
                QCoreApplication.translate("CVParameterLabels", "Measurement"),
                "choice",
                "width",
                choices=(
                    Choice("width", QCoreApplication.translate("CVParameterLabels", "Width")),
                    Choice("height", QCoreApplication.translate("CVParameterLabels", "Height")),
                    Choice("area", QCoreApplication.translate("CVParameterLabels", "Area")),
                    Choice("perimeter", QCoreApplication.translate("CVParameterLabels", "Perimeter")),
                    Choice("radius", QCoreApplication.translate("CVParameterLabels", "Radius")),
                    Choice("diameter", QCoreApplication.translate("CVParameterLabels", "Diameter")),
                    Choice("angle", QCoreApplication.translate("CVParameterLabels", "Angle")),
                    Choice("distance", QCoreApplication.translate("IndustrialMeasurements", "Расстояние")),
                ),
            ),
            ParamDef(
                "units",
                QCoreApplication.translate("CVParameterLabels", "Units"),
                "choice",
                "px",
                choices=(
                    Choice("px", QCoreApplication.translate("CVParameterLabels", "px")),
                    Choice("mm", QCoreApplication.translate("CVParameterLabels", "mm")),
                    Choice("deg", QCoreApplication.translate("CVParameterLabels", "deg")),
                    Choice("px2", QCoreApplication.translate("IndustrialMeasurements", "пикс.²")),
                    Choice("mm2", QCoreApplication.translate("IndustrialMeasurements", "мм²")),
                ),
            ),
            ParamDef("nominal", QCoreApplication.translate("CVParameterLabels", "Nominal"), "float", 0.0, -1000000.0, 1000000.0, 0.01, decimals=4),
            ParamDef("tolerance_minus", QCoreApplication.translate("CVParameterLabels", "Tolerance -"), "float", 0.0, 0.0, 1000000.0, 0.01, decimals=4),
            ParamDef("tolerance_plus", QCoreApplication.translate("CVParameterLabels", "Tolerance +"), "float", 0.0, 0.0, 1000000.0, 0.01, decimals=4),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False) -> CVResult:
        return CVResult()

    def run_as_step(self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None) -> CVResult:
        industrial = _industrial_payload(state)
        try:
            envelope = connected_envelope(state)
        except (ValueError, TypeError) as exc:
            return CVResult.failure(str(exc), status=CVResultStatus.USER_CONFIG_ERROR,
                                    code="industrial_measurement_required", source=self.step_type)
        measurements = envelope["measurements"]
        if not measurements:
            return CVResult.failure(
                "check_tolerance requires industrial measurements.",
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="industrial_measurement_required",
                source=self.step_type,
            )
        units = str(params.get("units", "px") or "px").strip().lower()
        measurement = str(params.get("measurement", "width") or "width").strip().lower()
        try:
            raw_numbers = [params.get(key, 0.0) for key in ("nominal", "tolerance_minus", "tolerance_plus")]
            if any(isinstance(value, bool) for value in raw_numbers):
                raise ValueError("Tolerance numbers cannot be boolean.")
            nominal, tolerance_minus, tolerance_plus = map(float, raw_numbers)
        except (ValueError, TypeError, OverflowError) as exc:
            return CVResult.failure(str(exc), status=CVResultStatus.USER_CONFIG_ERROR,
                                    code="invalid_tolerance_spec", source=self.step_type)
        if (
            not np.isfinite(nominal)
            or not np.isfinite(tolerance_minus)
            or not np.isfinite(tolerance_plus)
            or tolerance_minus < 0.0
            or tolerance_plus < 0.0
        ):
            return CVResult.failure(
                "check_tolerance requires finite non-negative tolerances.",
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="invalid_tolerance_spec",
                source=self.step_type,
            )
        lower_bound = nominal - tolerance_minus
        upper_bound = nominal + tolerance_plus
        if not np.isfinite(lower_bound) or not np.isfinite(upper_bound):
            return CVResult.failure("Tolerance bounds must be finite.",
                                    status=CVResultStatus.USER_CONFIG_ERROR,
                                    code="invalid_tolerance_spec", source=self.step_type)
        decisions: list[dict[str, Any]] = []
        for row in measurements:
            quantity = row["quantities"].get(measurement)
            if quantity is None:
                return CVResult.failure(
                    f"Quantity {measurement!r} is missing from connected industrial measurements.",
                    status=CVResultStatus.USER_CONFIG_ERROR,
                    code="industrial_measurement_required",
                    source=self.step_type,
                    details={"measurement_key": measurement},
                )
            if quantity["unit"] != units:
                return CVResult.failure(
                    f"Measurement unit {quantity['unit']!r} does not match requested {units!r}.",
                    status=CVResultStatus.USER_CONFIG_ERROR, code="industrial_measurement_unit_mismatch", source=self.step_type)
            value = float(quantity["value"])
            delta = value - nominal
            decision_passed = lower_bound <= value <= upper_bound
            decisions.append(
                {
                    "decision_id": f"{dict(dict(state.get('data') or {}).get('_industrial_values_producer') or {}).get('step_id') or self.step_type}:tolerance:{len(decisions)}",
                    "kind": "nominal_tolerance",
                    "measurement_id": row.get("measurement_id", ""),
                    "measurement": measurement,
                    "units": units,
                    "value": value,
                    "nominal": nominal,
                    "tolerance_minus": tolerance_minus,
                    "tolerance_plus": tolerance_plus,
                    "lower_bound": lower_bound,
                    "upper_bound": upper_bound,
                    "delta": delta,
                    "passed": decision_passed,
                    "status": "PASS" if decision_passed else "FAIL",
                }
            )
        existing_decisions = list(industrial.get("decisions", []) or [])
        existing_decisions.extend(decisions)
        industrial["decisions"] = existing_decisions
        passed = all(item["passed"] for item in decisions)
        typed_decisions = [{"decision_id": row["decision_id"], "kind": row["kind"],
                            "measurement_id": row["measurement_id"], "quantity": measurement,
                            "unit": units, "value": row["value"], "passed": row["passed"],
                            "spec": {key: row[key] for key in ("nominal", "tolerance_minus", "tolerance_plus")}}
                           for row in decisions]
        return CVResult(
            values=payload_with_decisions(envelope, typed_decisions),
            data={"industrial": industrial},
            metrics={
                "industrial.check_tolerance.passed": passed,
                "industrial.check_tolerance.count": len(decisions),
            },
            status=CVResultStatus.OK,
            preserve_derived_payloads=True,
        )


class EmitResultStep(TypedCVMethod):
    name = "_IndustrialEmitResult"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Emit Result")
    step_type = "emit_result"
    category = "industrial"
    pipeline_only = True
    supports_ui = False
    terminal_in_pipeline = True
    node_family = CVNodeFamily.GENERAL
    input_ports = (
        CVInputPort("values", CVDataKind.VALUES, "Measurements and decisions", optional=True),
    )
    output_ports = (
        CVOutputPort("values", CVDataKind.VALUES, "Measurements and decisions", optional=True),
        CVOutputPort("artifacts", CVDataKind.ARTIFACTS, "Result artifact"),
    )

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (ParamDef("result_key", QCoreApplication.translate("CVParameterLabels", "Result key"), "str", "industrial_result"),)

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False) -> CVResult:
        return CVResult()

    def run_as_step(self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None) -> CVResult:
        key = str(params.get("result_key", "industrial_result") or "industrial_result")
        industrial = _industrial_payload(state)
        return CVResult(
            values=state.get("values"),
            artifacts={key: industrial},
            data={"industrial": industrial},
            metrics={"industrial.emit_result.key": key},
            status=CVResultStatus.OK,
            preserve_derived_payloads=True,
        )


def _odd_at_least(value: int, minimum: int) -> int:
    out = max(int(value), int(minimum))
    if out % 2 == 0:
        out += 1
    return out


def _mask_uint8(mask: Any) -> np.ndarray:
    array = np.asarray(mask)
    if array.ndim == 3:
        array = cv2.cvtColor(array, cv2.COLOR_BGR2GRAY)
    return (array > 0).astype(np.uint8) * 255


def _industrial_payload(state: Dict[str, Any]) -> dict[str, Any]:
    data = dict(state.get("data", {}) or {})
    return dict(data.get("industrial", {}) or {})


def _resolve_mm_per_pixel(params: Dict[str, Any], state: Dict[str, Any]) -> float:
    for value in (
        params.get("mm_per_pixel"),
        dict(state.get("data", {}) or {}).get("mm_per_pixel"),
    ):
        try:
            numeric = float(value)
            if numeric > 0.0:
                return numeric
        except Exception:
            pass
    industrial = _industrial_payload(state)
    spatial = dict(industrial.get("spatial", {}) or {})
    try:
        numeric = float(spatial.get("mm_per_pixel"))
        return numeric if numeric > 0.0 else 0.0
    except Exception:
        return 0.0


def _resolve_current_to_world(state: Dict[str, Any]) -> np.ndarray | None:
    industrial = _industrial_payload(state)
    spatial = dict(industrial.get("spatial", {}) or {})
    raw_transform = spatial.get("world_transform")
    if raw_transform is None:
        return None
    if isinstance(raw_transform, (list, tuple)) and not raw_transform:
        return None
    world_transform = np.asarray(raw_transform, dtype=np.float64)
    if world_transform.shape != (3, 3):
        return None
    spatial_state = ensure_spatial_state(
        dict(state.get("data", {}) or {}),
        base_image=state.get("base_img"),
        current_image=state.get("img"),
    )
    return world_transform @ spatial_state.current_to_base_matrix()


def _measure_contour(
    contour: Any,
    index: int,
    mm_per_pixel: float,
    *,
    current_to_world: np.ndarray | None = None,
) -> dict[str, Any]:
    x, y, width, height = cv2.boundingRect(contour)
    area_px = float(cv2.contourArea(contour))
    perimeter_px = float(cv2.arcLength(contour, True))
    row = {
        "measurement_id": f"contour_{index + 1:03d}",
        "kind": "contour",
        "space": "current_px",
        "contour_index": index,
        "bbox_px": {"x": int(x), "y": int(y), "width": int(width), "height": int(height)},
        "width_px": float(width),
        "height_px": float(height),
        "area_px": area_px,
        "perimeter_px": perimeter_px,
    }
    if current_to_world is not None:
        contour_points = np.asarray(contour, dtype=np.float64).reshape(-1, 2)
        world_points = _transform_world_points(contour_points, current_to_world)
        bbox_corners = np.asarray(
            [
                [float(x), float(y)],
                [float(x + width), float(y)],
                [float(x + width), float(y + height)],
                [float(x), float(y + height)],
            ],
            dtype=np.float64,
        )
        world_bbox = _transform_world_points(bbox_corners, current_to_world)
        min_world = np.min(world_bbox, axis=0)
        max_world = np.max(world_bbox, axis=0)
        world_contour = np.asarray(world_points, dtype=np.float32).reshape(-1, 1, 2)
        row.update(
            {
                "width_mm": float(max_world[0] - min_world[0]),
                "height_mm": float(max_world[1] - min_world[1]),
                "area_mm": abs(float(cv2.contourArea(world_contour))),
                "perimeter_mm": float(cv2.arcLength(world_contour, True)),
                "world_bbox_mm": {
                    "x": float(min_world[0]),
                    "y": float(min_world[1]),
                    "width": float(max_world[0] - min_world[0]),
                    "height": float(max_world[1] - min_world[1]),
                },
                "measurement_transform": [
                    [float(value) for value in matrix_row]
                    for matrix_row in current_to_world
                ],
                "measurement_basis": "world_transform",
            }
        )
    elif mm_per_pixel > 0.0:
        row.update(
            {
                "width_mm": float(width) * mm_per_pixel,
                "height_mm": float(height) * mm_per_pixel,
                "area_mm": area_px * mm_per_pixel * mm_per_pixel,
                "perimeter_mm": perimeter_px * mm_per_pixel,
                "mm_per_pixel": mm_per_pixel,
                "measurement_basis": "mm_per_pixel",
            }
        )
    return row


def _transform_world_points(points: np.ndarray, matrix: np.ndarray) -> np.ndarray:
    coordinates = np.asarray(points, dtype=np.float64).reshape(-1, 2)
    homogeneous = np.concatenate(
        [coordinates, np.ones((coordinates.shape[0], 1), dtype=np.float64)],
        axis=1,
    )
    mapped = (np.asarray(matrix, dtype=np.float64) @ homogeneous.T).T
    denominator = mapped[:, 2]
    if np.any(np.abs(denominator) < 1e-12):
        raise ValueError("world_transform maps measurement points to infinity.")
    return mapped[:, :2] / denominator[:, None]
