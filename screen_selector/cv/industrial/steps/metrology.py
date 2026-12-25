from __future__ import annotations

from PySide6.QtCore import QCoreApplication

import math
from typing import Any, Dict, Iterable, Tuple

import cv2
import numpy as np

from ...methods.core.nodes import TypedCVMethod
from ...methods.core.schema import Choice, ParamDef
from ...methods.core.schema_helpers import defaults_from_schema
from ...methods.core.types import (
    CVDataKind,
    CVInputPort,
    CVNodeFamily,
    CVOutputPort,
    CVResult,
    CVResultStatus,
)
from .contracts import (
    WORLD_TRANSFORM_WHEN_WORLD_MM,
    WORLD_UNITS_WHEN_MM,
)
from .methods import (
    _industrial_payload,
    _resolve_current_to_world,
    _resolve_mm_per_pixel,
    _transform_world_points,
)
from .value_method import IndustrialMeasurementMethod
from ..measurement_values import measurement_result


_SELECTION_POLICY_SCHEMA = ParamDef(
    "selection_policy",
    QCoreApplication.translate("CVParameterLabels", "Selection policy"),
    "choice",
    "single",
    choices=(
        Choice("single", QCoreApplication.translate("CVParameterLabels", "Require single")),
        Choice("largest", QCoreApplication.translate("CVParameterLabels", "Largest")),
        Choice("all", QCoreApplication.translate("CVParameterLabels", "All")),
    ),
)
_UNITS_SCHEMA = ParamDef(
    "units",
    QCoreApplication.translate("CVParameterLabels", "Units"),
    "choice",
    "px",
    choices=(Choice("px", QCoreApplication.translate("CVParameterLabels", "px")), Choice("mm", QCoreApplication.translate("CVParameterLabels", "mm"))),
)
_MM_PER_PIXEL_SCHEMA = ParamDef(
    "mm_per_pixel",
    QCoreApplication.translate("CVParameterLabels", "mm/px"),
    "float",
    0.0,
    0.0,
    100000.0,
    0.001,
    decimals=4,
)


class MeasureRotatedRectStep(IndustrialMeasurementMethod):
    name = "_IndustrialMeasureRotatedRect"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Measure Rotated Rect")
    step_type = "measure_rotated_rect"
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
        return (_UNITS_SCHEMA, _MM_PER_PIXEL_SCHEMA, _SELECTION_POLICY_SCHEMA)

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False) -> CVResult:
        return CVResult()

    def run_as_step(self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None) -> CVResult:
        selected = _select_contours(params, state, self.step_type)
        if isinstance(selected, CVResult):
            return selected
        context = _measurement_context(params, state, self.step_type)
        if isinstance(context, CVResult):
            return context
        units, mm_per_pixel, current_to_world = context
        try:
            rows = [
                _measure_rotated_rect(index, contour, mm_per_pixel, current_to_world=current_to_world)
                for index, contour in selected
            ]
        except ValueError as exc:
            return CVResult.failure(
                f"measure_rotated_rect could not apply world_transform: {exc}",
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="invalid_world_transform",
                source=self.step_type,
            )
        return _append_measurements(
            state,
            rows,
            step_type=self.step_type, units=units, current_to_world=current_to_world,
            metrics={
                "industrial.measure_rotated_rect.count": len(rows),
                "industrial.measure_rotated_rect.units": units,
            },
        )


class MeasureCircleStep(IndustrialMeasurementMethod):
    name = "_IndustrialMeasureCircle"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Measure Circle")
    step_type = "measure_circle"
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
        return (_UNITS_SCHEMA, _MM_PER_PIXEL_SCHEMA, _SELECTION_POLICY_SCHEMA)

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False) -> CVResult:
        return CVResult()

    def run_as_step(self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None) -> CVResult:
        selected = _select_contours(params, state, self.step_type)
        if isinstance(selected, CVResult):
            return selected
        context = _measurement_context(params, state, self.step_type)
        if isinstance(context, CVResult):
            return context
        units, mm_per_pixel, current_to_world = context
        try:
            rows = [
                _measure_circle(index, contour, mm_per_pixel, current_to_world=current_to_world)
                for index, contour in selected
            ]
        except ValueError as exc:
            return CVResult.failure(
                f"measure_circle could not apply world_transform: {exc}",
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="invalid_world_transform",
                source=self.step_type,
            )
        return _append_measurements(
            state,
            rows,
            step_type=self.step_type, units=units, current_to_world=current_to_world,
            metrics={
                "industrial.measure_circle.count": len(rows),
                "industrial.measure_circle.units": units,
            },
        )


class MeasureAngleStep(IndustrialMeasurementMethod):
    name = "_IndustrialMeasureAngle"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Measure Angle")
    step_type = "measure_angle"
    category = "industrial"
    pipeline_only = True
    supports_ui = False
    node_family = CVNodeFamily.GENERAL
    spatial_input_requirements = WORLD_TRANSFORM_WHEN_WORLD_MM
    input_ports = (
        CVInputPort("image", CVDataKind.IMAGE, "Image"),
    )
    output_ports = (
        CVOutputPort("values", CVDataKind.VALUES, "Measurement"),
    )

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        point_params = []
        for key in ("x1", "y1", "x2", "y2", "x3", "y3", "x4", "y4"):
            point_params.append(ParamDef(key, key.upper(), "float", 0.0, -1000000.0, 1000000.0, 0.1))
        return (
            *point_params,
            ParamDef(
                "space",
                QCoreApplication.translate("CVParameterLabels", "Space"),
                "choice",
                "current_px",
                choices=(
                    Choice("current_px", QCoreApplication.translate("CVParameterLabels", "Current px")),
                    Choice("world_mm", QCoreApplication.translate("CVParameterLabels", "World mm")),
                ),
            ),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False) -> CVResult:
        return CVResult()

    def run_as_step(self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None) -> CVResult:
        space = str(params.get("space", "current_px") or "").strip().lower()
        if space not in {"current_px", "world_mm"}:
            return CVResult.failure(
                f"measure_angle space {space!r} is invalid.",
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="invalid_action_contract",
                source=self.step_type,
            )
        points_result = _angle_points(params, img, self.step_type)
        if isinstance(points_result, CVResult):
            return points_result
        points_px = points_result
        points = points_px
        current_to_world = None
        row: dict[str, Any] = {
            "measurement_id": "angle_001",
            "kind": "angle",
            "space": space,
            "points_px": _point_rows(points_px),
        }
        if space == "world_mm":
            current_to_world = _resolve_current_to_world(state)
            if current_to_world is None:
                return CVResult.failure(
                    "measure_angle requested world_mm space without world_transform.",
                    status=CVResultStatus.USER_CONFIG_ERROR,
                    code="missing_world_transform",
                    source=self.step_type,
                )
            try:
                points = _transform_world_points(points_px, current_to_world)
            except ValueError as exc:
                return CVResult.failure(
                    f"measure_angle could not apply world_transform: {exc}",
                    status=CVResultStatus.USER_CONFIG_ERROR,
                    code="invalid_world_transform",
                    source=self.step_type,
                )
            row["points_world_mm"] = _point_rows(points)
            row["measurement_basis"] = "world_transform"
        else:
            row["measurement_basis"] = "pixel_geometry"

        angle_deg = _line_angle_deg(points[0], points[1], points[2], points[3])
        if angle_deg is None:
            return CVResult.failure(
                "measure_angle requires two non-zero line segments.",
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="invalid_action_contract",
                source=self.step_type,
            )
        row["angle_deg"] = angle_deg
        row["value"] = angle_deg
        row["unit"] = "deg"
        return _append_measurements(
            state,
            [row],
            step_type=self.step_type, units="deg", current_to_world=current_to_world,
            metrics={
                "industrial.measure_angle.angle_deg": angle_deg,
                "industrial.measure_angle.space": space,
            },
        )


def _select_contours(
    params: Dict[str, Any],
    state: Dict[str, Any],
    step_type: str,
) -> list[tuple[int, Any]] | CVResult:
    contours = list(state.get("contours") or [])
    if not contours:
        return CVResult.failure(
            f"{step_type} requires contours from a previous industrial step.",
            status=CVResultStatus.USER_CONFIG_ERROR,
            code="industrial_contours_required",
            source=step_type,
        )
    selection_policy = str(params.get("selection_policy", "single") or "").strip().lower()
    if selection_policy not in {"single", "largest", "all"}:
        return CVResult.failure(
            f"{step_type} selection_policy {selection_policy!r} is invalid.",
            status=CVResultStatus.USER_CONFIG_ERROR,
            code="invalid_action_contract",
            source=step_type,
        )
    if selection_policy == "single" and len(contours) != 1:
        return CVResult.failure(
            f"{step_type} requires an explicit selection policy for multiple contours.",
            status=CVResultStatus.USER_CONFIG_ERROR,
            code="ambiguous_contour_selection",
            source=step_type,
            details={"contour_count": len(contours)},
        )
    indexed = list(enumerate(contours))
    if selection_policy == "largest":
        return [max(indexed, key=lambda item: cv2.contourArea(item[1]))]
    return indexed


def _measurement_context(
    params: Dict[str, Any],
    state: Dict[str, Any],
    step_type: str,
) -> tuple[str, float, np.ndarray | None] | CVResult:
    units = str(params.get("units", "px") or "px").strip().lower()
    if units not in {"px", "mm"}:
        return CVResult.failure(
            f"{step_type} does not support units {units!r}.",
            status=CVResultStatus.USER_CONFIG_ERROR,
            code="invalid_action_contract",
            source=step_type,
        )
    mm_per_pixel = _resolve_mm_per_pixel(params, state)
    current_to_world = _resolve_current_to_world(state)
    if units == "mm" and mm_per_pixel <= 0.0 and current_to_world is None:
        return CVResult.failure(
            f"{step_type} requested mm units without mm_per_pixel or world_transform.",
            status=CVResultStatus.USER_CONFIG_ERROR,
            code="missing_world_transform",
            source=step_type,
        )
    return units, mm_per_pixel, current_to_world


def _measure_rotated_rect(
    index: int,
    contour: Any,
    mm_per_pixel: float,
    *,
    current_to_world: np.ndarray | None,
) -> dict[str, Any]:
    points_px = _contour_points(contour)
    rect = cv2.minAreaRect(points_px.astype(np.float32).reshape(-1, 1, 2))
    center, size, angle_deg = rect
    width_px, height_px = float(size[0]), float(size[1])
    box_px = cv2.boxPoints(rect)
    row: dict[str, Any] = {
        "measurement_id": f"rotated_rect_{index + 1:03d}",
        "kind": "rotated_rect",
        "space": "current_px",
        "contour_index": int(index),
        "center_px": {"x": float(center[0]), "y": float(center[1])},
        "width_px": width_px,
        "height_px": height_px,
        "area_px": width_px * height_px,
        "perimeter_px": 2.0 * (width_px + height_px),
        "angle_deg": float(angle_deg),
        "box_points_px": _point_rows(box_px),
    }
    if current_to_world is not None:
        points_world = _transform_world_points(points_px, current_to_world)
        rect_world = cv2.minAreaRect(points_world.astype(np.float32).reshape(-1, 1, 2))
        center_world, size_world, angle_world = rect_world
        width_mm, height_mm = float(size_world[0]), float(size_world[1])
        row.update(
            {
                "center_mm": {"x": float(center_world[0]), "y": float(center_world[1])},
                "width_mm": width_mm,
                "height_mm": height_mm,
                "area_mm": width_mm * height_mm,
                "perimeter_mm": 2.0 * (width_mm + height_mm),
                "angle_world_deg": float(angle_world),
                "box_points_mm": _point_rows(cv2.boxPoints(rect_world)),
                "measurement_basis": "world_transform",
            }
        )
    elif mm_per_pixel > 0.0:
        row.update(
            {
                "width_mm": width_px * mm_per_pixel,
                "height_mm": height_px * mm_per_pixel,
                "area_mm": width_px * height_px * mm_per_pixel * mm_per_pixel,
                "perimeter_mm": 2.0 * (width_px + height_px) * mm_per_pixel,
                "mm_per_pixel": mm_per_pixel,
                "measurement_basis": "mm_per_pixel",
            }
        )
    else:
        row["measurement_basis"] = "pixel_geometry"
    return row


def _measure_circle(
    index: int,
    contour: Any,
    mm_per_pixel: float,
    *,
    current_to_world: np.ndarray | None,
) -> dict[str, Any]:
    points_px = _contour_points(contour)
    center_px, radius_px = cv2.minEnclosingCircle(points_px.astype(np.float32).reshape(-1, 1, 2))
    radius = float(radius_px)
    row: dict[str, Any] = {
        "measurement_id": f"circle_{index + 1:03d}",
        "kind": "circle",
        "space": "current_px",
        "contour_index": int(index),
        "center_px": {"x": float(center_px[0]), "y": float(center_px[1])},
        "radius_px": radius,
        "diameter_px": 2.0 * radius,
        "area_px": math.pi * radius * radius,
        "perimeter_px": 2.0 * math.pi * radius,
    }
    if current_to_world is not None:
        points_world = _transform_world_points(points_px, current_to_world)
        center_world, radius_world = cv2.minEnclosingCircle(points_world.astype(np.float32).reshape(-1, 1, 2))
        radius_mm = float(radius_world)
        row.update(
            {
                "center_mm": {"x": float(center_world[0]), "y": float(center_world[1])},
                "radius_mm": radius_mm,
                "diameter_mm": 2.0 * radius_mm,
                "area_mm": math.pi * radius_mm * radius_mm,
                "perimeter_mm": 2.0 * math.pi * radius_mm,
                "measurement_basis": "world_transform",
            }
        )
    elif mm_per_pixel > 0.0:
        radius_mm = radius * mm_per_pixel
        row.update(
            {
                "radius_mm": radius_mm,
                "diameter_mm": 2.0 * radius_mm,
                "area_mm": math.pi * radius_mm * radius_mm,
                "perimeter_mm": 2.0 * math.pi * radius_mm,
                "mm_per_pixel": mm_per_pixel,
                "measurement_basis": "mm_per_pixel",
            }
        )
    else:
        row["measurement_basis"] = "pixel_geometry"
    return row


def _angle_points(params: Dict[str, Any], img: np.ndarray, step_type: str) -> np.ndarray | CVResult:
    try:
        points = np.asarray(
            [
                [float(params.get("x1", 0.0)), float(params.get("y1", 0.0))],
                [float(params.get("x2", 0.0)), float(params.get("y2", 0.0))],
                [float(params.get("x3", 0.0)), float(params.get("y3", 0.0))],
                [float(params.get("x4", 0.0)), float(params.get("y4", 0.0))],
            ],
            dtype=np.float64,
        )
    except (TypeError, ValueError) as exc:
        return CVResult.failure(
            f"measure_angle point coordinates are invalid: {exc}",
            status=CVResultStatus.USER_CONFIG_ERROR,
            code="invalid_action_contract",
            source=step_type,
        )
    if not np.all(np.isfinite(points)):
        return CVResult.failure(
            "measure_angle point coordinates must be finite.",
            status=CVResultStatus.USER_CONFIG_ERROR,
            code="invalid_action_contract",
            source=step_type,
        )
    height, width = img.shape[:2]
    outside = (
        np.any(points[:, 0] < 0.0)
        or np.any(points[:, 0] >= float(width))
        or np.any(points[:, 1] < 0.0)
        or np.any(points[:, 1] >= float(height))
    )
    if outside:
        return CVResult.failure(
            "measure_angle points must be inside the current image.",
            status=CVResultStatus.USER_CONFIG_ERROR,
            code="point_outside_image",
            source=step_type,
            details={"image_shape": [int(height), int(width)], "points": points.tolist()},
        )
    return points


def _line_angle_deg(a1: np.ndarray, a2: np.ndarray, b1: np.ndarray, b2: np.ndarray) -> float | None:
    first = np.asarray(a2, dtype=np.float64) - np.asarray(a1, dtype=np.float64)
    second = np.asarray(b2, dtype=np.float64) - np.asarray(b1, dtype=np.float64)
    first_norm = float(np.linalg.norm(first))
    second_norm = float(np.linalg.norm(second))
    if first_norm <= 1e-12 or second_norm <= 1e-12:
        return None
    cosine = float(np.dot(first, second) / (first_norm * second_norm))
    cosine = max(-1.0, min(1.0, cosine))
    angle = math.degrees(math.acos(cosine))
    return min(angle, 180.0 - angle) if angle > 90.0 else angle


def _append_measurements(
    state: Dict[str, Any],
    rows: Iterable[dict[str, Any]],
    *,
    step_type: str,
    units: str,
    current_to_world=None,
    metrics: dict[str, Any],
) -> CVResult:
    return measurement_result(
        state, rows, step_type=step_type, units=units,
        metrics=metrics, current_to_world=current_to_world,
    )


def _contour_points(contour: Any) -> np.ndarray:
    points = np.asarray(contour, dtype=np.float64).reshape(-1, 2)
    if points.shape[0] <= 0:
        raise ValueError("contour has no points.")
    if not np.all(np.isfinite(points)):
        raise ValueError("contour contains non-finite points.")
    return points


def _point_rows(points: Any) -> list[dict[str, float]]:
    coordinates = np.asarray(points, dtype=np.float64).reshape(-1, 2)
    return [{"x": float(point[0]), "y": float(point[1])} for point in coordinates]
