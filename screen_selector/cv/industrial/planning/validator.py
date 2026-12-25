from __future__ import annotations

import logging
import math
from typing import Any

from ...app_mode import AppMode
from ...methods.core.contracts import (
    CVContractEvaluationError,
    CVSpatialCapability,
)
from ...methods.core.registry import get_method_by_step_type
from ..domain.coordinates import SpatialContract
from ..domain.diagnostics import IndustrialDiagnostic
from ..domain.plans import INDUSTRIAL_CV_PLAN_SCHEMA, IndustrialCvPlan
from .compiler import IndustrialActionCompileError, bind_industrial_action


logger = logging.getLogger(__name__)


INDUSTRIAL_SIDE_EFFECT_STEP_TYPES = {
    "export_vector",
    "export_gcode_basic",
    "emit_file",
    "emit_api",
    "emit_plc",
    "emit_gcode",
}


class IndustrialPlanValidationError(ValueError):
    def __init__(self, diagnostics: tuple[IndustrialDiagnostic, ...]):
        self.diagnostics = diagnostics
        message = diagnostics[0].message if diagnostics else "Industrial CV plan is invalid."
        super().__init__(message)


def validate_industrial_plan(
    plan: IndustrialCvPlan,
    *,
    allow_side_effect_steps: bool = False,
    raise_on_error: bool = True,
) -> tuple[IndustrialDiagnostic, ...]:
    diagnostics: list[IndustrialDiagnostic] = []
    if plan.cv_mode is not AppMode.INDUSTRIAL:
        diagnostics.append(
            IndustrialDiagnostic(
                code="invalid_action_contract",
                message="Industrial plan must declare cv_mode='industrial'.",
                plan_id=plan.plan_id,
                required={"cv_mode": "industrial"},
                found={"cv_mode": getattr(plan.cv_mode, "value", plan.cv_mode)},
                safe_action="Set plan cv_mode to 'industrial' and validate again.",
                details={"cv_mode": getattr(plan.cv_mode, "value", plan.cv_mode)},
            )
        )
    if plan.schema_version != INDUSTRIAL_CV_PLAN_SCHEMA:
        diagnostics.append(
            IndustrialDiagnostic(
                code="invalid_action_contract",
                message=(
                    "Industrial plan schema_version must be "
                    f"{INDUSTRIAL_CV_PLAN_SCHEMA!r}."
                ),
                plan_id=plan.plan_id,
                required={"schema_version": INDUSTRIAL_CV_PLAN_SCHEMA},
                found={"schema_version": plan.schema_version},
                safe_action="Regenerate the plan with the supported Industrial CV schema.",
                details={"schema_version": plan.schema_version},
            )
        )
    if not str(plan.plan_id or "").strip():
        diagnostics.append(
            IndustrialDiagnostic(
                code="invalid_action_contract",
                message="Industrial plan_id is required.",
                required={"plan_id": "non-empty"},
                found={"plan_id": str(plan.plan_id or "")},
                safe_action="Assign a stable non-empty plan_id and validate again.",
            )
        )
    if not plan.actions:
        diagnostics.append(
            IndustrialDiagnostic(
                code="invalid_action_contract",
                message="Industrial plan must contain at least one action.",
                plan_id=plan.plan_id,
                required={"action_count_min": 1},
                found={"action_count": 0},
                safe_action="Add an Industrial action before running the plan.",
            )
        )

    seen_action_ids: set[str] = set()
    for action in plan.actions:
        # Results, recipes and evidence materials are keyed by action_id.
        # Reject collisions before execution rather than overwriting a result.
        if action.action_id in seen_action_ids:
            diagnostics.append(
                IndustrialDiagnostic(
                    code="duplicate_action_id",
                    message="Industrial action_id must be unique within the plan.",
                    plan_id=plan.plan_id,
                    action_id=action.action_id,
                    required={"action_id": "unique within plan"},
                    found={"action_id": action.action_id},
                    safe_action="Assign a distinct action_id to each action and validate again.",
                )
            )
        seen_action_ids.add(action.action_id)
        effective_spatial = plan.spatial
        try:
            _bound_action, effective_spatial, _bindings = bind_industrial_action(
                plan,
                action,
            )
        except IndustrialActionCompileError as exc:
            diagnostics.append(
                IndustrialDiagnostic(
                    code=exc.code,
                    message=str(exc),
                    plan_id=plan.plan_id,
                    action_id=action.action_id,
                    step_id=exc.step_id,
                    required={"action_contract": "compilable"},
                    found={"compile_error": str(exc)},
                    safe_action="Correct the action bindings or spatial contract and validate again.",
                )
            )
        available_spatial_capabilities = _spatial_capabilities(
            effective_spatial,
            {},
        )
        step_types = [str(step.step_type or "").strip() for step in action.steps]
        if "align_reference_ecc" in step_types:
            align_index = step_types.index("align_reference_ecc")
            for downstream in action.steps[align_index + 1 :]:
                if str(downstream.step_type or "").strip() != "reference_diff":
                    continue
                alignment = str(
                    dict(downstream.params or {}).get("alignment", "none")
                    or "none"
                ).strip().lower()
                if alignment != "none":
                    diagnostics.append(
                        IndustrialDiagnostic(
                            code="industrial_double_alignment",
                            message=(
                                "reference_diff after align_reference_ecc must use "
                                "alignment='none'."
                            ),
                            plan_id=plan.plan_id,
                            action_id=action.action_id,
                            step_id=downstream.id,
                            step_type=downstream.step_type,
                            required={"alignment": "none"},
                            found={"alignment": alignment},
                            safe_action=(
                                "Disable downstream reference_diff alignment and "
                                "run ECC only once."
                            ),
                        )
                    )
        if not str(action.action_id or "").strip():
            diagnostics.append(
                IndustrialDiagnostic(
                    code="invalid_action_contract",
                    message="Industrial action_id is required.",
                    plan_id=plan.plan_id,
                    action_id=action.action_id,
                    required={"action_id": "non-empty"},
                    found={"action_id": str(action.action_id or "")},
                    safe_action="Assign a stable non-empty action_id and validate again.",
                )
            )
        if not str(action.action_type or "").strip():
            diagnostics.append(
                IndustrialDiagnostic(
                    code="invalid_action_contract",
                    message="Industrial action_type is required.",
                    plan_id=plan.plan_id,
                    action_id=action.action_id,
                    required={"action_type": "non-empty"},
                    found={"action_type": str(action.action_type or "")},
                    safe_action="Select an explicit Industrial action_type and validate again.",
                )
            )
        if not str(action.source_ref or "").strip():
            diagnostics.append(
                IndustrialDiagnostic(
                    code="invalid_action_contract",
                    message="Industrial action source_ref is required.",
                    plan_id=plan.plan_id,
                    action_id=action.action_id,
                    required={"source_ref": "resolvable input reference"},
                    found={"source_ref": str(action.source_ref or "")},
                    safe_action="Select an available Industrial input source and validate again.",
                )
            )
        if not action.steps:
            diagnostics.append(
                IndustrialDiagnostic(
                    code="invalid_action_contract",
                    message="Industrial action must contain at least one step.",
                    plan_id=plan.plan_id,
                    action_id=action.action_id,
                    required={"step_count_min": 1},
                    found={"step_count": 0},
                    safe_action="Add at least one Industrial-compatible step.",
                )
            )
        for step in action.steps:
            step_type = str(step.step_type or "").strip()
            if not step_type:
                diagnostics.append(
                    IndustrialDiagnostic(
                        code="invalid_action_contract",
                        message="Industrial action step_type is required.",
                        plan_id=plan.plan_id,
                        action_id=action.action_id,
                        step_id=step.id,
                        required={"step_type": "non-empty"},
                        found={"step_type": str(step.step_type or "")},
                        safe_action="Select a registered Industrial step type.",
                    )
                )
                continue
            method = get_method_by_step_type(
                step_type,
                cv_mode=AppMode.INDUSTRIAL,
            )
            if method is None:
                diagnostics.append(
                    IndustrialDiagnostic(
                        code="mode_step_not_registered",
                        message=(
                            f"Step {step_type!r} is not registered for "
                            "industrial CV mode."
                        ),
                        plan_id=plan.plan_id,
                        action_id=action.action_id,
                        step_id=step.id,
                        step_type=step_type,
                        required={
                            "step_registration": {
                                "cv_mode": "industrial",
                                "step_type": step_type,
                            }
                        },
                        found={"registered": False},
                        safe_action="Replace the step with an Industrial-registered step or register it explicitly.",
                    )
                )
            if step_type in {
                "align_reference_ecc",
                "reference_diff",
                "template_match",
            } and not str(
                step.params.get("reference_ref") or ""
            ).strip():
                diagnostics.append(
                    IndustrialDiagnostic(
                        code="reference_missing",
                        message=(
                            f"Industrial step {step_type!r} requires reference_ref."
                        ),
                        plan_id=plan.plan_id,
                        action_id=action.action_id,
                        step_id=step.id,
                        step_type=step_type,
                        required={"reference_ref": "resolvable input reference"},
                        found={"reference_ref": str(step.params.get("reference_ref") or "")},
                        safe_action="Select an available reference input before running this step.",
                    )
                )
            if _has_side_effect(step_type, step.params, action.side_effects) and not allow_side_effect_steps:
                diagnostics.append(
                    IndustrialDiagnostic(
                        code="side_effect_not_allowed",
                        message=(
                            f"Industrial step {step_type!r} declares a side effect, "
                            "but this run does not allow side-effect steps."
                        ),
                        plan_id=plan.plan_id,
                        action_id=action.action_id,
                        step_id=step.id,
                        step_type=step_type,
                        required={"allow_side_effect_steps": True},
                        found={"allow_side_effect_steps": False},
                        safe_action="Use preview/dry-run, then explicitly enable side-effect steps only after review.",
                    )
                )
            descriptor = method.get_descriptor() if method is not None else None
            spatial_behavior = (
                descriptor.spatial_behavior
                if descriptor is not None
                else None
            )
            try:
                step_spatial_capabilities = set(
                    available_spatial_capabilities
                )
                if _positive(step.params.get("mm_per_pixel")):
                    step_spatial_capabilities.add(
                        CVSpatialCapability.WORLD_SCALE
                    )
                missing_spatial = (
                    spatial_behavior.missing_requirements(
                        step.params,
                        step_spatial_capabilities,
                    )
                    if spatial_behavior is not None
                    else ()
                )
            except CVContractEvaluationError as exc:
                diagnostics.append(
                    IndustrialDiagnostic(
                        code="invalid_action_contract",
                        message=(
                            f"Industrial step {step_type!r} has an invalid "
                            f"spatial contract parameter: {exc}"
                        ),
                        plan_id=plan.plan_id,
                        action_id=action.action_id,
                        step_id=step.id,
                        step_type=step_type,
                        required={"conditional_parameters": "scalar values"},
                        found={"params": dict(step.params or {})},
                        safe_action=(
                            "Correct the step parameter types and validate "
                            "the plan again."
                        ),
                    )
                )
                missing_spatial = ()
            for requirement in missing_spatial:
                required_capabilities = [
                    item.value for item in requirement.any_of
                ]
                transform_only = required_capabilities == [
                    CVSpatialCapability.WORLD_TRANSFORM.value
                ]
                diagnostics.append(
                    IndustrialDiagnostic(
                        code="missing_world_transform",
                        message=(
                            f"Industrial step {step_type!r} "
                            + (
                                "requires world_transform."
                                if transform_only
                                else (
                                    "requests millimeter units without mm_per_pixel "
                                    "or world_transform."
                                )
                            )
                        ),
                        plan_id=plan.plan_id,
                        action_id=action.action_id,
                        step_id=step.id,
                        step_type=step_type,
                        required={
                            "spatial_requirement": requirement.key,
                            "any_of": required_capabilities,
                        },
                        found={
                            "capabilities": sorted(
                                item.value
                                for item in step_spatial_capabilities
                            ),
                        },
                        safe_action=(
                            "Configure and verify a world transform before "
                            "using world-space geometry."
                            if transform_only
                            else (
                                "Configure and verify calibration before "
                                "using millimeter units."
                            )
                        ),
                    )
                )
            if spatial_behavior is not None:
                available_spatial_capabilities = set(
                    spatial_behavior.output_capabilities(
                        available_spatial_capabilities
                    )
                )

    result = tuple(diagnostics)
    for diagnostic in result:
        logger.error(
            "industrial.plan.validation code=%s plan_id=%s action_id=%s "
            "step_id=%s step_type=%s required=%s found=%s safe_action=%s",
            diagnostic.code,
            diagnostic.plan_id,
            diagnostic.action_id,
            diagnostic.step_id,
            diagnostic.step_type,
            diagnostic.required,
            diagnostic.found,
            diagnostic.safe_action,
        )
    if raise_on_error and any(item.severity == "error" for item in result):
        raise IndustrialPlanValidationError(result)
    return result


def _has_side_effect(step_type: str, params: dict[str, Any], action_side_effects: tuple[str, ...]) -> bool:
    if step_type in INDUSTRIAL_SIDE_EFFECT_STEP_TYPES:
        return True
    if action_side_effects:
        return True
    raw = params.get("side_effect") or params.get("side_effects")
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, (list, tuple, dict)):
        return bool(raw)
    return bool(str(raw or "").strip())


def _spatial_capabilities(
    spatial: SpatialContract,
    params: dict[str, Any],
) -> set[CVSpatialCapability]:
    capabilities: set[CVSpatialCapability] = set()
    if bool(spatial.world_transform):
        capabilities.add(CVSpatialCapability.WORLD_TRANSFORM)
    if _positive(spatial.mm_per_pixel):
        capabilities.add(CVSpatialCapability.WORLD_SCALE)
    if _positive(params.get("mm_per_pixel")):
        capabilities.add(CVSpatialCapability.WORLD_SCALE)
    return capabilities


def _positive(value: Any) -> bool:
    try:
        numeric = float(value)
        return math.isfinite(numeric) and numeric > 0.0
    except Exception:
        return False
