from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from html import escape
from importlib import import_module
from io import StringIO
import json
from typing import Any, Dict, Tuple

import numpy as np

from ...methods.core.schema import Choice, ParamDef
from ...methods.core.schema_helpers import defaults_from_schema
from ...methods.core.spatial import ensure_spatial_state
from ...methods.core.types import (
    CVDataKind,
    CVInputPort,
    CVNodeFamily,
    CVOutputPort,
    CVResult,
    CVResultStatus,
)
from .contracts import WORLD_UNITS_REQUIRED, WORLD_UNITS_WHEN_MM
from ...methods.core.nodes import TypedCVMethod
from .value_method import IndustrialMeasurementMethod
from ..measurement_values import connected_envelope
from ...programmable.values import CVValuePayload


class StopOnFailStep(IndustrialMeasurementMethod):
    name = "_IndustrialStopOnFail"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Stop On Fail")
    step_type = "stop_on_fail"
    category = "industrial"
    pipeline_only = True
    supports_ui = False
    node_family = CVNodeFamily.GENERAL
    input_ports = (
        CVInputPort("values", CVDataKind.VALUES, "Decision"),
    )
    output_ports = (
        CVOutputPort("values", CVDataKind.VALUES, "Decisions"),
    )

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef(
                "policy",
                QCoreApplication.translate("CVParameterLabels", "Policy"),
                "choice",
                "any_failed",
                choices=(
                    Choice("any_failed", QCoreApplication.translate("CVParameterLabels", "Any failed")),
                    Choice("latest", QCoreApplication.translate("CVParameterLabels", "Latest")),
                ),
            ),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(self, panel, roi_img, params, *, force_save: bool = False) -> CVResult:
        return CVResult.failure(
            "stop_on_fail requires industrial decisions.",
            status=CVResultStatus.USER_CONFIG_ERROR,
            code="industrial_decision_required",
            source=self.step_type,
            stop_pipeline=True,
            stop_reason="decision_missing",
        )

    def run_as_step(
        self,
        img: np.ndarray,
        params: Dict[str, Any],
        state: Dict[str, Any],
        *,
        panel=None,
    ) -> CVResult:
        industrial = _industrial_payload(state)
        try:
            envelope = connected_envelope(state)
        except (ValueError, TypeError) as exc:
            return CVResult.failure(
                str(exc), status=CVResultStatus.USER_CONFIG_ERROR,
                code="industrial_decision_required", source=self.step_type,
                stop_pipeline=True, stop_reason="decision_missing",
            )
        decisions = envelope["decisions"]
        if not decisions:
            return CVResult.failure(
                "stop_on_fail requires at least one industrial decision.",
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="industrial_decision_required",
                source=self.step_type,
                data={"industrial": industrial},
                stop_pipeline=True,
                stop_reason="decision_missing",
                preserve_derived_payloads=True,
            )
        policy = str(params.get("policy", "any_failed") or "").strip().lower()
        if policy not in {"any_failed", "latest"}:
            return CVResult.failure(
                f"stop_on_fail does not support policy {policy!r}.",
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="invalid_action_contract",
                source=self.step_type,
                data={"industrial": industrial},
                stop_pipeline=True,
                stop_reason="invalid_stop_policy",
                preserve_derived_payloads=True,
            )
        outcomes = [_decision_passed(item) for item in decisions]
        if any(outcome is None for outcome in outcomes):
            return CVResult.failure(
                (
                    "stop_on_fail decisions must declare passed or "
                    "status=PASS|FAIL."
                ),
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="invalid_action_contract",
                source=self.step_type,
                data={"industrial": industrial},
                stop_pipeline=True,
                stop_reason="invalid_decision_contract",
                preserve_derived_payloads=True,
            )
        failed = (
            any(outcome is False for outcome in outcomes)
            if policy == "any_failed"
            else outcomes[-1] is False
        )
        stop_state = {
            "policy": policy,
            "decision_count": len(decisions),
            "stopped": bool(failed),
            "reason": "decision_failed" if failed else "decisions_passed",
        }
        industrial["stop"] = stop_state
        return CVResult(
            values=CVValuePayload(envelope),
            data={"industrial": industrial},
            metrics={
                "industrial.stop_on_fail.stopped": bool(failed),
                "industrial.stop_on_fail.policy": policy,
            },
            status=CVResultStatus.OK,
            preserve_derived_payloads=True,
            stop_pipeline=bool(failed),
            stop_reason="decision_failed" if failed else "",
        )


class ExportVectorStep(TypedCVMethod):
    name = "_IndustrialExportVector"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Export Vector")
    step_type = "export_vector"
    category = "industrial"
    pipeline_only = True
    supports_ui = False
    terminal_in_pipeline = True
    node_family = CVNodeFamily.GENERAL
    spatial_input_requirements = WORLD_UNITS_WHEN_MM
    input_ports = (
        CVInputPort("contours", CVDataKind.CONTOURS, "Contours"),
    )
    output_ports = (
        CVOutputPort("artifacts", CVDataKind.ARTIFACTS, "Vector artifact"),
    )

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef(
                "format",
                QCoreApplication.translate("CVParameterLabels", "Format"),
                "choice",
                "svg",
                choices=(Choice("svg", QCoreApplication.translate("CVParameterLabels", "SVG")), Choice("dxf", QCoreApplication.translate("CVParameterLabels", "DXF"))),
            ),
            ParamDef(
                "units",
                QCoreApplication.translate("CVParameterLabels", "Units"),
                "choice",
                "px",
                choices=(Choice("px", QCoreApplication.translate("CVParameterLabels", "px")), Choice("mm", QCoreApplication.translate("CVParameterLabels", "mm"))),
            ),
            ParamDef(
                "origin",
                QCoreApplication.translate("CVParameterLabels", "Origin"),
                "choice",
                "top_left",
                choices=(Choice("top_left", QCoreApplication.translate("CVParameterLabels", "Top left")),),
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
            ParamDef("include_metadata", QCoreApplication.translate("CVParameterLabels", "Include metadata"), "bool", True),
            ParamDef("artifact_key", QCoreApplication.translate("CVParameterLabels", "Artifact key"), "str", "vector_export"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(self, panel, roi_img, params, *, force_save: bool = False) -> CVResult:
        return CVResult.failure(
            "export_vector requires contours.",
            status=CVResultStatus.USER_CONFIG_ERROR,
            code="industrial_contours_required",
            source=self.step_type,
        )

    def run_as_step(
        self,
        img: np.ndarray,
        params: Dict[str, Any],
        state: Dict[str, Any],
        *,
        panel=None,
    ) -> CVResult:
        contours = list(state.get("contours") or [])
        if not contours:
            return CVResult.failure(
                "export_vector requires contours.",
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="industrial_contours_required",
                source=self.step_type,
            )
        vector_format = str(params.get("format", "svg") or "").strip().lower()
        units = str(params.get("units", "px") or "").strip().lower()
        origin = str(params.get("origin", "top_left") or "").strip().lower()
        artifact_key = str(
            params.get("artifact_key", "vector_export") or ""
        ).strip()
        if vector_format not in {"svg", "dxf"}:
            return _invalid(
                self.step_type,
                f"export_vector does not support format {vector_format!r}.",
            )
        if units not in {"px", "mm"}:
            return _invalid(
                self.step_type,
                f"export_vector does not support units {units!r}.",
            )
        if origin != "top_left":
            return _invalid(
                self.step_type,
                f"export_vector does not support origin {origin!r}.",
            )
        if not artifact_key:
            return _invalid(
                self.step_type,
                "export_vector artifact_key is required.",
            )

        try:
            vector_contours, transform_ref = _vector_contours(
                contours,
                units=units,
                params=params,
                state=state,
                step_type=self.step_type,
            )
        except ValueError as exc:
            return CVResult.failure(
                str(exc),
                status=CVResultStatus.USER_CONFIG_ERROR,
                code=(
                    "missing_world_transform"
                    if "mm_per_pixel or world_transform" in str(exc)
                    else "invalid_world_transform"
                ),
                source=self.step_type,
            )
        all_points = np.concatenate(vector_contours, axis=0)
        minimum = np.min(all_points, axis=0)
        maximum = np.max(all_points, axis=0)
        width = float(maximum[0] - minimum[0])
        height = float(maximum[1] - minimum[1])
        industrial = _industrial_payload(state)
        metadata = {
            "artifact_role": "industrial_vector_export",
            "format": vector_format,
            "media_type": (
                "image/svg+xml"
                if vector_format == "svg"
                else "image/vnd.dxf"
            ),
            "units": units,
            "origin": origin,
            "transform_ref": transform_ref,
            "contour_count": len(vector_contours),
            "width": width,
            "height": height,
            "plan_id": str(industrial.get("plan_id") or ""),
            "run_id": str(industrial.get("run_id") or ""),
            "action_id": str(industrial.get("action_id") or ""),
            "source_step_type": self.step_type,
            "warnings": [],
        }
        if vector_format == "svg":
            content = _svg_document(
                vector_contours,
                metadata=metadata,
                include_metadata=bool(params.get("include_metadata", True)),
            )
        else:
            try:
                content = _dxf_document(vector_contours, metadata=metadata)
            except ModuleNotFoundError as exc:
                return CVResult.failure(
                    "export_vector format='dxf' requires the ezdxf package.",
                    status=CVResultStatus.USER_CONFIG_ERROR,
                    code="missing_dependency",
                    source=self.step_type,
                    details={"package": "ezdxf", "import_error": str(exc)},
                )
        artifact = {**metadata, "content": content}
        artifact_rows = list(industrial.get("artifacts", []) or [])
        artifact_rows.append(dict(metadata))
        industrial["artifacts"] = artifact_rows
        return CVResult(
            artifacts={artifact_key: artifact},
            data={"industrial": industrial},
            metrics={
                "industrial.export_vector.artifact_key": artifact_key,
                "industrial.export_vector.contour_count": len(vector_contours),
                "industrial.export_vector.units": units,
            },
            status=CVResultStatus.OK,
            preserve_derived_payloads=True,
        )


class ExportGcodeBasicStep(TypedCVMethod):
    name = "_IndustrialExportGcodeBasic"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Export Basic G-Code")
    step_type = "export_gcode_basic"
    category = "industrial"
    pipeline_only = True
    supports_ui = False
    terminal_in_pipeline = True
    node_family = CVNodeFamily.GENERAL
    spatial_input_requirements = WORLD_UNITS_REQUIRED
    input_ports = (
        CVInputPort("contours", CVDataKind.CONTOURS, "Contours"),
    )
    output_ports = (
        CVOutputPort("artifacts", CVDataKind.ARTIFACTS, "G-Code artifact"),
    )

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef(
                "dialect",
                QCoreApplication.translate("CVParameterLabels", "Dialect"),
                "choice",
                "basic_rs274",
                choices=(Choice("basic_rs274", QCoreApplication.translate("CVParameterLabels", "Basic RS-274")),),
            ),
            ParamDef(
                "units",
                QCoreApplication.translate("CVParameterLabels", "Units"),
                "choice",
                "mm",
                choices=(Choice("mm", QCoreApplication.translate("CVParameterLabels", "mm")),),
            ),
            ParamDef("safe_z", QCoreApplication.translate("CVParameterLabels", "Safe Z"), "float", 5.0, -100000.0, 100000.0, 0.1, decimals=4),
            ParamDef("cut_z", QCoreApplication.translate("CVParameterLabels", "Cut Z"), "float", -1.0, -100000.0, 100000.0, 0.1, decimals=4),
            ParamDef("feed_rate", QCoreApplication.translate("CVParameterLabels", "Feed rate"), "float", 300.0, 0.001, 1000000.0, 1.0, decimals=4),
            ParamDef("spindle", QCoreApplication.translate("CVParameterLabels", "Spindle"), "bool", False),
            ParamDef("mm_per_pixel", QCoreApplication.translate("CVParameterLabels", "mm/px"), "float", 0.0, 0.0, 100000.0, 0.001, decimals=4),
            ParamDef("artifact_key", QCoreApplication.translate("CVParameterLabels", "Artifact key"), "str", "gcode_export"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(self, panel, roi_img, params, *, force_save: bool = False) -> CVResult:
        return CVResult.failure(
            "export_gcode_basic requires contours.",
            status=CVResultStatus.USER_CONFIG_ERROR,
            code="industrial_contours_required",
            source=self.step_type,
        )

    def run_as_step(
        self,
        img: np.ndarray,
        params: Dict[str, Any],
        state: Dict[str, Any],
        *,
        panel=None,
    ) -> CVResult:
        contours = list(state.get("contours") or [])
        if not contours:
            return CVResult.failure(
                "export_gcode_basic requires contours.",
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="industrial_contours_required",
                source=self.step_type,
            )
        dialect = str(params.get("dialect", "basic_rs274") or "").strip().lower()
        units = str(params.get("units", "mm") or "").strip().lower()
        artifact_key = str(params.get("artifact_key", "gcode_export") or "").strip()
        if dialect != "basic_rs274":
            return _invalid(
                self.step_type,
                f"export_gcode_basic does not support dialect {dialect!r}.",
            )
        if units != "mm":
            return _invalid(
                self.step_type,
                "export_gcode_basic only supports units='mm'.",
            )
        if not artifact_key:
            return _invalid(
                self.step_type,
                "export_gcode_basic artifact_key is required.",
            )
        numeric = _gcode_numeric_params(params, self.step_type)
        if isinstance(numeric, CVResult):
            return numeric
        safe_z, cut_z, feed_rate = numeric
        try:
            toolpaths, transform_ref = _vector_contours(
                contours,
                units="mm",
                params=params,
                state=state,
                step_type=self.step_type,
            )
        except ValueError as exc:
            return CVResult.failure(
                str(exc),
                status=CVResultStatus.USER_CONFIG_ERROR,
                code=(
                    "missing_world_transform"
                    if "mm_per_pixel or world_transform" in str(exc)
                    else "invalid_world_transform"
                ),
                source=self.step_type,
            )

        warnings = [
            "basic_rs274_dry_run_only",
            "no_tool_compensation_or_machine_postprocessor",
        ]
        industrial = _industrial_payload(state)
        metadata = {
            "artifact_role": "industrial_gcode_export",
            "format": "gcode",
            "media_type": "text/plain",
            "dialect": dialect,
            "units": "mm",
            "dry_run": True,
            "transform_ref": transform_ref,
            "contour_count": len(toolpaths),
            "safe_z": safe_z,
            "cut_z": cut_z,
            "feed_rate": feed_rate,
            "spindle": bool(params.get("spindle", False)),
            "plan_id": str(industrial.get("plan_id") or ""),
            "run_id": str(industrial.get("run_id") or ""),
            "action_id": str(industrial.get("action_id") or ""),
            "source_step_type": self.step_type,
            "warnings": warnings,
        }
        artifact = {
            **metadata,
            "content": _gcode_document(toolpaths, metadata=metadata),
        }
        artifact_rows = list(industrial.get("artifacts", []) or [])
        artifact_rows.append(dict(metadata))
        industrial["artifacts"] = artifact_rows
        return CVResult(
            artifacts={artifact_key: artifact},
            data={"industrial": industrial},
            metrics={
                "industrial.export_gcode_basic.artifact_key": artifact_key,
                "industrial.export_gcode_basic.contour_count": len(toolpaths),
                "industrial.export_gcode_basic.dry_run": True,
            },
            status=CVResultStatus.OK,
            preserve_derived_payloads=True,
        )


def _vector_contours(
    contours: list,
    *,
    units: str,
    params: dict,
    state: dict,
    step_type: str,
) -> tuple[list[np.ndarray], str]:
    arrays = [
        np.asarray(contour, dtype=np.float64).reshape(-1, 2)
        for contour in contours
    ]
    if any(points.shape[0] < 2 for points in arrays):
        raise ValueError(f"{step_type} contours must contain at least two points.")
    if any(not np.all(np.isfinite(points)) for points in arrays):
        raise ValueError(f"{step_type} contour points must be finite.")
    if units == "px":
        return arrays, "current_px"
    current_to_world = _resolve_current_to_world(state)
    if current_to_world is not None:
        return (
            [_transform_points(points, current_to_world) for points in arrays],
            "world_transform",
        )
    mm_per_pixel = _resolve_mm_per_pixel(params, state)
    if mm_per_pixel <= 0.0:
        raise ValueError(
            f"{step_type} requested mm units without mm_per_pixel or world_transform."
        )
    return [points * mm_per_pixel for points in arrays], "mm_per_pixel"


def _gcode_numeric_params(params: dict, step_type: str) -> tuple[float, float, float] | CVResult:
    try:
        safe_z = float(params.get("safe_z", 5.0))
        cut_z = float(params.get("cut_z", -1.0))
        feed_rate = float(params.get("feed_rate", 300.0))
    except (TypeError, ValueError) as exc:
        return _invalid(step_type, f"export_gcode_basic numeric params are invalid: {exc}")
    if not all(np.isfinite(value) for value in (safe_z, cut_z, feed_rate)):
        return _invalid(step_type, "export_gcode_basic numeric params must be finite.")
    if feed_rate <= 0.0:
        return _invalid(step_type, "export_gcode_basic feed_rate must be positive.")
    return safe_z, cut_z, feed_rate


def _gcode_document(
    toolpaths: list[np.ndarray],
    *,
    metadata: dict[str, Any],
) -> str:
    safe_z = float(metadata["safe_z"])
    cut_z = float(metadata["cut_z"])
    feed_rate = float(metadata["feed_rate"])
    spindle = bool(metadata.get("spindle", False))
    lines = [
        "(Generated by Screph industrial export_gcode_basic)",
        "(DRY RUN ARTIFACT: review before any machine use)",
        "(Dialect: basic_rs274)",
        "G21",
        "G90",
        f"G0 Z{_number(safe_z)}",
    ]
    if spindle:
        lines.append("M3")
    for index, points in enumerate(toolpaths, start=1):
        lines.append(f"(Contour {index})")
        start = points[0]
        lines.append(f"G0 X{_number(start[0])} Y{_number(start[1])}")
        lines.append(f"G1 Z{_number(cut_z)} F{_number(feed_rate)}")
        for point in points[1:]:
            lines.append(
                f"G1 X{_number(point[0])} Y{_number(point[1])} F{_number(feed_rate)}"
            )
        lines.append(
            f"G1 X{_number(start[0])} Y{_number(start[1])} F{_number(feed_rate)}"
        )
        lines.append(f"G0 Z{_number(safe_z)}")
    if spindle:
        lines.append("M5")
    lines.append("M30")
    return "\n".join(lines) + "\n"


def _resolve_mm_per_pixel(params: dict, state: dict) -> float:
    raw_param = params.get("mm_per_pixel")
    if raw_param not in (None, ""):
        try:
            numeric = float(raw_param)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"export_vector mm_per_pixel is invalid: {exc}") from exc
        if not np.isfinite(numeric) or numeric < 0.0:
            raise ValueError(
                "export_vector mm_per_pixel must be finite and non-negative."
            )
        if numeric > 0.0:
            return numeric
    spatial = dict(_industrial_payload(state).get("spatial", {}) or {})
    raw_spatial = spatial.get("mm_per_pixel")
    if raw_spatial in (None, ""):
        return 0.0
    numeric = float(raw_spatial)
    return numeric if np.isfinite(numeric) and numeric > 0.0 else 0.0


def _resolve_current_to_world(state: dict) -> np.ndarray | None:
    spatial = dict(_industrial_payload(state).get("spatial", {}) or {})
    raw_transform = spatial.get("world_transform")
    if raw_transform is None:
        return None
    if isinstance(raw_transform, (list, tuple)) and not raw_transform:
        return None
    world_transform = np.asarray(raw_transform, dtype=np.float64)
    if world_transform.shape != (3, 3) or not np.all(np.isfinite(world_transform)):
        raise ValueError("export_vector world_transform must be a finite 3x3 matrix.")
    spatial_state = ensure_spatial_state(
        dict(state.get("data", {}) or {}),
        base_image=state.get("base_img"),
        current_image=state.get("img"),
    )
    return world_transform @ spatial_state.current_to_base_matrix()


def _transform_points(points: np.ndarray, matrix: np.ndarray) -> np.ndarray:
    homogeneous = np.concatenate(
        [points, np.ones((points.shape[0], 1), dtype=np.float64)],
        axis=1,
    )
    mapped = (matrix @ homogeneous.T).T
    denominator = mapped[:, 2]
    if np.any(np.abs(denominator) < 1e-12):
        raise ValueError("export_vector world_transform maps points to infinity.")
    return mapped[:, :2] / denominator[:, None]


def _svg_document(
    contours: list[np.ndarray],
    *,
    metadata: dict[str, Any],
    include_metadata: bool,
) -> str:
    all_points = np.concatenate(contours, axis=0)
    minimum = np.min(all_points, axis=0)
    maximum = np.max(all_points, axis=0)
    width = max(float(maximum[0] - minimum[0]), 1e-9)
    height = max(float(maximum[1] - minimum[1]), 1e-9)
    unit = str(metadata.get("units") or "px")
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" '
            f'viewBox="{_number(minimum[0])} {_number(minimum[1])} '
            f'{_number(width)} {_number(height)}" '
            f'width="{_number(width)}{unit}" height="{_number(height)}{unit}">'
        ),
    ]
    if include_metadata:
        metadata_json = json.dumps(
            metadata,
            ensure_ascii=True,
            sort_keys=True,
            separators=(",", ":"),
        )
        lines.append(f"  <metadata>{escape(metadata_json)}</metadata>")
    lines.append('  <g fill="none" stroke="black" stroke-width="1">')
    for points in contours:
        commands = [
            f"M {_number(points[0, 0])} {_number(points[0, 1])}"
        ]
        commands.extend(
            f"L {_number(point[0])} {_number(point[1])}"
            for point in points[1:]
        )
        commands.append("Z")
        lines.append(f'    <path d="{" ".join(commands)}"/>')
    lines.extend(("  </g>", "</svg>"))
    return "\n".join(lines) + "\n"


def _dxf_document(
    contours: list[np.ndarray],
    *,
    metadata: dict[str, Any],
) -> str:
    ezdxf = import_module("ezdxf")
    doc = ezdxf.new("R2010")
    try:
        if str(metadata.get("units") or "").lower() == "mm":
            doc.units = getattr(getattr(ezdxf, "units", object()), "MM", 4)
    except Exception:
        pass
    modelspace = doc.modelspace()
    for points in contours:
        vertices = [(float(point[0]), float(point[1])) for point in points]
        modelspace.add_lwpolyline(vertices, format="xy", close=True)
    stream = StringIO()
    doc.write(stream)
    return stream.getvalue()


def _number(value: Any) -> str:
    return f"{float(value):.6f}".rstrip("0").rstrip(".") or "0"


def _industrial_payload(state: Dict[str, Any]) -> dict[str, Any]:
    data = dict(state.get("data", {}) or {})
    return dict(data.get("industrial", {}) or {})


def _decision_passed(decision: dict[str, Any]) -> bool | None:
    if isinstance(decision.get("passed"), bool):
        return bool(decision["passed"])
    status = str(decision.get("status") or "").strip().upper()
    if status == "PASS":
        return True
    if status == "FAIL":
        return False
    return None


def _invalid(step_type: str, message: str) -> CVResult:
    return CVResult.failure(
        message,
        status=CVResultStatus.USER_CONFIG_ERROR,
        code="invalid_action_contract",
        source=step_type,
    )
