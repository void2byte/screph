from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any, Callable

from ..domain.actions import IndustrialAction, IndustrialActionStep
from ..domain.coordinates import SpatialContract
from ..domain.plans import IndustrialCvPlan
from .validator import IndustrialPlanValidationError, validate_industrial_plan


@dataclass(frozen=True)
class IndustrialPresetDefinition:
    preset_id: str
    display_name: str
    required_inputs: tuple[str, ...]
    step_types: tuple[str, ...]
    target_type_ids: tuple[str, ...]
    has_side_effects: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "preset_id": self.preset_id,
            "display_name": self.display_name,
            "required_inputs": list(self.required_inputs),
            "step_types": list(self.step_types),
            "target_type_ids": list(self.target_type_ids),
            "has_side_effects": self.has_side_effects,
            "agent_draft_available": not self.has_side_effects,
        }


@dataclass(frozen=True)
class IndustrialPresetRequest:
    preset_id: str
    plan_id: str
    action_id: str
    source_ref: str
    roi: dict[str, Any]
    units: str = "px"
    spatial: SpatialContract = field(default_factory=SpatialContract)
    reference_ref: str = ""
    tolerance: dict[str, Any] = field(default_factory=dict)
    params: dict[str, dict[str, Any]] = field(default_factory=dict)


class IndustrialPresetBuildError(ValueError):
    def __init__(
        self,
        message: str,
        *,
        code: str = "invalid_preset_request",
        details: dict[str, Any] | None = None,
    ):
        self.code = str(code or "invalid_preset_request")
        self.details = dict(details or {})
        super().__init__(str(message or "Industrial preset build failed."))


_PRESETS = (
    IndustrialPresetDefinition(
        preset_id="measure_single_part",
        display_name="Measure Single Part",
        required_inputs=("source_image", "roi", "units", "tolerance_spec"),
        step_types=(
            "roi_extract",
            "threshold_mask",
            "find_contours",
            "measure_contour",
            "check_tolerance",
            "stop_on_fail",
            "emit_result",
        ),
        target_type_ids=("MEASUREMENT_ZONE", "TOLERANCE_REGION", "PART"),
    ),
    IndustrialPresetDefinition(
        preset_id="count_parts",
        display_name="Count Parts",
        required_inputs=("source_image", "roi"),
        step_types=(
            "roi_extract",
            "threshold_mask",
            "morphology",
            "find_contours",
            "measure_contour",
            "emit_result",
        ),
        target_type_ids=("PART",),
    ),
    IndustrialPresetDefinition(
        preset_id="reference_check",
        display_name="Reference Check",
        required_inputs=("source_image", "roi", "reference_image"),
        step_types=(
            "roi_extract",
            "reference_diff",
            "stop_on_fail",
            "emit_result",
        ),
        target_type_ids=("DEFECT",),
    ),
    IndustrialPresetDefinition(
        preset_id="registered_reference_check",
        display_name="Registered Reference Check (ECC)",
        required_inputs=("source_image", "roi", "reference_image"),
        step_types=(
            "roi_extract",
            "normalize_lighting",
            "align_reference_ecc",
            "reference_diff",
            "connected_components",
            "stop_on_fail",
            "emit_result",
        ),
        target_type_ids=("DEFECT",),
    ),
    IndustrialPresetDefinition(
        preset_id="vector_from_contour",
        display_name="Vector From Contour",
        required_inputs=("source_image", "roi", "units", "scale_if_mm"),
        step_types=(
            "roi_extract",
            "threshold_mask",
            "find_contours",
            "export_vector",
        ),
        target_type_ids=("TOOLPATH_ZONE", "PART"),
        has_side_effects=True,
    ),
)
_PRESET_BY_ID = {definition.preset_id: definition for definition in _PRESETS}


def list_industrial_presets() -> tuple[IndustrialPresetDefinition, ...]:
    return _PRESETS


def get_industrial_preset(preset_id: str) -> IndustrialPresetDefinition:
    normalized = str(preset_id or "").strip()
    definition = _PRESET_BY_ID.get(normalized)
    if definition is None:
        raise IndustrialPresetBuildError(
            f"Unknown industrial preset: {normalized!r}.",
            code="unknown_preset",
            details={"preset_id": normalized},
        )
    return definition


def build_industrial_preset(
    request: IndustrialPresetRequest,
) -> IndustrialCvPlan:
    if not isinstance(request, IndustrialPresetRequest):
        raise TypeError(
            "build_industrial_preset requires an IndustrialPresetRequest."
        )
    definition = get_industrial_preset(request.preset_id)
    _validate_common_request(request, definition)
    builders: dict[str, Callable[[IndustrialPresetRequest], IndustrialAction]] = {
        "measure_single_part": _measure_single_part,
        "count_parts": _count_parts,
        "reference_check": _reference_check,
        "registered_reference_check": _registered_reference_check,
        "vector_from_contour": _vector_from_contour,
    }
    action = builders[definition.preset_id](request)
    plan = IndustrialCvPlan(
        plan_id=str(request.plan_id).strip(),
        spatial=request.spatial,
        actions=(action,),
        metadata={
            "preset_id": definition.preset_id,
            "preset_required_inputs": list(definition.required_inputs),
            "preset_step_types": list(definition.step_types),
            "generated_by": "industrial_preset_builder",
        },
    )
    try:
        validate_industrial_plan(
            plan,
            allow_side_effect_steps=definition.has_side_effects,
        )
    except IndustrialPlanValidationError as exc:
        diagnostic = exc.diagnostics[0] if exc.diagnostics else None
        raise IndustrialPresetBuildError(
            str(exc),
            code=(
                str(diagnostic.code)
                if diagnostic is not None
                else "invalid_preset_plan"
            ),
            details=(
                diagnostic.to_dict()
                if diagnostic is not None
                else {}
            ),
        ) from exc
    return plan


def _validate_common_request(
    request: IndustrialPresetRequest,
    definition: IndustrialPresetDefinition,
) -> None:
    if not str(request.plan_id or "").strip():
        raise IndustrialPresetBuildError(
            "Industrial preset plan_id is required.",
            code="preset_plan_id_required",
        )
    if not str(request.action_id or "").strip():
        raise IndustrialPresetBuildError(
            "Industrial preset action_id is required.",
            code="preset_action_id_required",
        )
    if not str(request.source_ref or "").strip():
        raise IndustrialPresetBuildError(
            "Industrial preset source_ref is required.",
            code="preset_source_required",
        )
    if not isinstance(request.roi, dict) or not request.roi:
        raise IndustrialPresetBuildError(
            "Industrial preset ROI is required.",
            code="preset_roi_required",
        )
    if not isinstance(request.spatial, SpatialContract):
        raise IndustrialPresetBuildError(
            "Industrial preset spatial must be a SpatialContract.",
            code="invalid_spatial_contract",
        )
    if "units" in definition.required_inputs:
        units = str(request.units or "").strip().lower()
        if units not in {"px", "mm"}:
            raise IndustrialPresetBuildError(
                f"Industrial preset units are invalid: {units!r}.",
                code="invalid_action_contract",
            )
        if units == "mm" and not request.spatial.has_world_units():
            raise IndustrialPresetBuildError(
                (
                    "Industrial preset mm units require mm_per_pixel or "
                    "world_transform."
                ),
                code="missing_world_transform",
            )
    if not isinstance(request.params, dict):
        raise IndustrialPresetBuildError(
            "Industrial preset params must be a step_type mapping.",
            code="invalid_preset_params",
        )
    unknown_steps = sorted(set(request.params) - set(definition.step_types))
    if unknown_steps:
        raise IndustrialPresetBuildError(
            "Industrial preset params contain unsupported step types.",
            code="invalid_preset_params",
            details={"unsupported_step_types": unknown_steps},
        )
    for step_type, params in request.params.items():
        if not isinstance(params, dict):
            raise IndustrialPresetBuildError(
                f"Industrial preset params for {step_type!r} must be an object.",
                code="invalid_preset_params",
            )


def _measure_single_part(request: IndustrialPresetRequest) -> IndustrialAction:
    tolerance = dict(request.tolerance or {})
    nominal = _finite_required(tolerance, "nominal", "preset_tolerance_required")
    if "tolerance" in tolerance:
        tolerance_minus = tolerance_plus = _finite_required(
            tolerance,
            "tolerance",
            "preset_tolerance_required",
        )
    else:
        tolerance_minus = _finite_required(
            tolerance,
            "tolerance_minus",
            "preset_tolerance_required",
        )
        tolerance_plus = _finite_required(
            tolerance,
            "tolerance_plus",
            "preset_tolerance_required",
        )
    if tolerance_minus < 0.0 or tolerance_plus < 0.0:
        raise IndustrialPresetBuildError(
            "Industrial preset tolerance must be non-negative.",
            code="invalid_tolerance_spec",
        )
    units = str(request.units).strip().lower()
    measure_params = _step_params(
        request,
        "measure_contour",
        {"units": units, "selection_policy": "largest"},
    )
    measure_params["units"] = units
    decision_params = _step_params(
        request,
        "check_tolerance",
        {
            "measurement": str(tolerance.get("measurement") or "width"),
            "units": units,
            "nominal": nominal,
            "tolerance_minus": tolerance_minus,
            "tolerance_plus": tolerance_plus,
        },
    )
    decision_params.update(
        {
            "units": units,
            "nominal": nominal,
            "tolerance_minus": tolerance_minus,
            "tolerance_plus": tolerance_plus,
        }
    )
    return _action(
        request,
        steps=(
            _roi_step(request),
            _step(request, "threshold_mask", {"method": "fixed", "threshold": 127}),
            _step(request, "find_contours", {"area_min": 1.0}),
            IndustrialActionStep("measure_contour", "measure_contour", measure_params),
            IndustrialActionStep("check_tolerance", "check_tolerance", decision_params),
            _step(request, "stop_on_fail", {}),
            _step(request, "emit_result", {"result_key": "industrial_result"}),
        ),
    )


def _count_parts(request: IndustrialPresetRequest) -> IndustrialAction:
    return _action(
        request,
        steps=(
            _roi_step(request),
            _step(request, "threshold_mask", {"method": "fixed", "threshold": 127}),
            _step(
                request,
                "morphology",
                {"operation": "open", "kernel_size": 3, "iterations": 1},
            ),
            _step(request, "find_contours", {"area_min": 1.0}),
            _step(
                request,
                "measure_contour",
                {"units": "px", "selection_policy": "all"},
            ),
            _step(request, "emit_result", {"result_key": "industrial_result"}),
        ),
    )


def _reference_check(request: IndustrialPresetRequest) -> IndustrialAction:
    reference_ref = str(request.reference_ref or "").strip()
    if not reference_ref:
        raise IndustrialPresetBuildError(
            "reference_check preset requires reference_ref.",
            code="preset_reference_required",
        )
    diff_params = _step_params(
        request,
        "reference_diff",
        {
            "reference_ref": reference_ref,
            "alignment": "none",
            "diff_threshold": 24,
            "max_changed_area_px2": 0,
        },
    )
    diff_params["reference_ref"] = reference_ref
    return _action(
        request,
        steps=(
            _roi_step(request),
            IndustrialActionStep("reference_diff", "reference_diff", diff_params),
            _step(request, "stop_on_fail", {}),
            _step(request, "emit_result", {"result_key": "industrial_result"}),
        ),
    )


def _registered_reference_check(
    request: IndustrialPresetRequest,
) -> IndustrialAction:
    reference_ref = str(request.reference_ref or "").strip()
    if not reference_ref:
        raise IndustrialPresetBuildError(
            "registered_reference_check preset requires reference_ref.",
            code="preset_reference_required",
        )
    align_params = _step_params(
        request,
        "align_reference_ecc",
        {
            "reference_ref": reference_ref,
            "motion_model": "translation",
            "initializer": "phase_translation",
            "max_iterations": 200,
            "epsilon": 1e-6,
            "min_correlation": 0.7,
            "min_overlap_ratio": 0.7,
            "min_texture_std": 2.0,
            "max_translation_px": 64.0,
            "max_rotation_deg": 10.0,
            "max_scale_deviation": 0.15,
            "max_shear": 0.15,
        },
    )
    align_params["reference_ref"] = reference_ref
    diff_params = _step_params(
        request,
        "reference_diff",
        {
            "reference_ref": reference_ref,
            "alignment": "none",
            "diff_threshold": 24,
            "max_changed_area_px2": 0,
        },
    )
    diff_params.update(
        {"reference_ref": reference_ref, "alignment": "none"}
    )
    return _action(
        request,
        steps=(
            _roi_step(request),
            _step(
                request,
                "normalize_lighting",
                {"method": "clahe", "clip_limit": 2.0, "tile_grid_size": 8},
            ),
            IndustrialActionStep(
                "align_reference_ecc",
                "align_reference_ecc",
                align_params,
            ),
            IndustrialActionStep("reference_diff", "reference_diff", diff_params),
            _step(
                request,
                "connected_components",
                {"connectivity": 8, "area_min": 1, "area_max": 1000000000},
            ),
            _step(request, "stop_on_fail", {}),
            _step(request, "emit_result", {"result_key": "industrial_result"}),
        ),
    )


def _vector_from_contour(request: IndustrialPresetRequest) -> IndustrialAction:
    units = str(request.units).strip().lower()
    export_params = _step_params(
        request,
        "export_vector",
        {"format": "svg", "units": units, "origin": "top_left"},
    )
    export_params.update({"format": "svg", "units": units})
    return _action(
        request,
        steps=(
            _roi_step(request),
            _step(request, "threshold_mask", {"method": "fixed", "threshold": 127}),
            _step(request, "find_contours", {"area_min": 1.0}),
            IndustrialActionStep("export_vector", "export_vector", export_params),
        ),
        side_effects=("vector_artifact",),
    )


def _action(
    request: IndustrialPresetRequest,
    *,
    steps: tuple[IndustrialActionStep, ...],
    side_effects: tuple[str, ...] = (),
) -> IndustrialAction:
    return IndustrialAction(
        action_id=str(request.action_id).strip(),
        action_type=str(request.preset_id).strip(),
        source_ref=str(request.source_ref).strip(),
        roi=dict(request.roi),
        params={"preset_id": str(request.preset_id).strip()},
        side_effects=side_effects,
        steps=steps,
    )


def _roi_step(request: IndustrialPresetRequest) -> IndustrialActionStep:
    params = _step_params(request, "roi_extract", {"source": "action.roi"})
    params["source"] = "action.roi"
    return IndustrialActionStep("roi_extract", "roi_extract", params)


def _step(
    request: IndustrialPresetRequest,
    step_type: str,
    defaults: dict[str, Any],
) -> IndustrialActionStep:
    return IndustrialActionStep(
        id=step_type,
        step_type=step_type,
        params=_step_params(request, step_type, defaults),
    )


def _step_params(
    request: IndustrialPresetRequest,
    step_type: str,
    defaults: dict[str, Any],
) -> dict[str, Any]:
    return {**dict(defaults), **dict(request.params.get(step_type, {}) or {})}


def _finite_required(payload: dict, key: str, code: str) -> float:
    if key not in payload:
        raise IndustrialPresetBuildError(
            f"Industrial preset tolerance field {key!r} is required.",
            code=code,
        )
    try:
        value = float(payload[key])
    except (TypeError, ValueError) as exc:
        raise IndustrialPresetBuildError(
            f"Industrial preset tolerance field {key!r} must be numeric.",
            code="invalid_tolerance_spec",
        ) from exc
    if not math.isfinite(value):
        raise IndustrialPresetBuildError(
            f"Industrial preset tolerance field {key!r} must be finite.",
            code="invalid_tolerance_spec",
        )
    return value
