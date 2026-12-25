from __future__ import annotations

from dataclasses import dataclass, field
import logging
from typing import Any, Mapping

from ...methods.core.types import CVFrame, is_problem_status
from ...pipeline.engine import run_pipeline_on_frame_traced
from ..domain.diagnostics import IndustrialDiagnostic
from ..domain.inputs import IndustrialInputBundle
from ..domain.plans import IndustrialCvPlan
from ..domain.runs import IndustrialCvRun
from ..execution_recipe import build_industrial_action_execution_recipe
from ..planning.compiler import compile_industrial_action
from ..planning.validator import validate_industrial_plan
from ..runtime_resources import (
    INDUSTRIAL_COMPONENT_MATERIAL_KEY,
    INDUSTRIAL_REGISTRATION_MATERIAL_KEY,
    INDUSTRIAL_RUNTIME_RESOURCES_KEY,
    IndustrialRuntimeResources,
    strip_runtime_resources,
)


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class IndustrialCvPlanRunnerConfig:
    allow_side_effect_steps: bool = False


@dataclass(frozen=True)
class IndustrialCvPlanRunResult:
    plan: IndustrialCvPlan
    run: IndustrialCvRun
    inputs: IndustrialInputBundle = field(repr=False, compare=False)
    evidence_materials: dict[str, dict[str, Any]] = field(
        default_factory=dict,
        repr=False,
        compare=False,
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "plan": self.plan.to_dict(),
            "run": self.run.to_dict(),
        }


@dataclass(frozen=True)
class IndustrialCvPlanRunner:
    config: IndustrialCvPlanRunnerConfig = IndustrialCvPlanRunnerConfig()

    def run_plan(
        self,
        plan: IndustrialCvPlan,
        inputs: IndustrialInputBundle,
        *,
        run_id: str = "",
    ) -> IndustrialCvPlanRunResult:
        if not isinstance(inputs, IndustrialInputBundle):
            raise TypeError(
                "IndustrialCvPlanRunner requires an IndustrialInputBundle."
            )
        validate_industrial_plan(
            plan,
            allow_side_effect_steps=self.config.allow_side_effect_steps,
        )
        resolved_run_id = str(run_id or f"industrial_{_safe_name(plan.plan_id)}_000001")
        diagnostics: list[IndustrialDiagnostic] = []
        traces: list[dict[str, Any]] = []
        outputs: dict[str, Any] = {}
        used_inputs: dict[str, dict[str, Any]] = {}
        execution_recipes: dict[str, dict[str, Any]] = {}
        evidence_materials: dict[str, dict[str, Any]] = {}

        for action in plan.actions:
            frame_input = inputs.get(action.source_ref)
            if frame_input is None:
                diagnostics.append(
                    IndustrialDiagnostic(
                        code="unsupported_source_adapter",
                        message=(
                            "Industrial runner could not resolve action source_ref "
                            f"{action.source_ref!r}."
                        ),
                        severity="error",
                        plan_id=plan.plan_id,
                        run_id=resolved_run_id,
                        action_id=action.action_id,
                        required={"source_ref": "resolvable input reference"},
                        found={
                            "source_ref": action.source_ref,
                            "available_source_refs": [
                                item.source_ref for item in inputs.frames
                            ],
                        },
                        safe_action=(
                            "Select an available Industrial input source and "
                            "rerun the plan."
                        ),
                        details={"source_ref": action.source_ref},
                    )
                )
                continue
            image = frame_input.image
            source_provenance = frame_input.provenance()
            used_inputs[frame_input.source_ref] = source_provenance

            compiled = compile_industrial_action(plan, action)
            spec = compiled.pipeline_spec
            frame = CVFrame.from_roi_image(image, source_identity={
                "source_ref": frame_input.source_ref, "content_hash": frame_input.content_hash,
            })
            frame.data[INDUSTRIAL_RUNTIME_RESOURCES_KEY] = (
                IndustrialRuntimeResources.from_bundle(inputs)
            )
            frame.data["industrial"] = {
                "spatial": compiled.spatial.to_dict(),
                "plan_id": plan.plan_id,
                "run_id": resolved_run_id,
                "action_id": action.action_id,
                "action_type": action.action_type,
                "bindings": [dict(item) for item in compiled.bindings],
                "source": source_provenance,
            }
            reference_inputs: list[dict[str, Any]] = []
            reference_frames: dict[str, Any] = {}
            for reference_ref in _reference_refs(compiled.action):
                reference_input = inputs.get(reference_ref)
                if reference_input is None:
                    continue
                provenance = reference_input.provenance()
                used_inputs[reference_input.source_ref] = provenance
                reference_inputs.append(provenance)
                reference_frames[reference_ref] = reference_input
            compiled_step_types = tuple(
                str(step.step_type or "").strip()
                for step in compiled.action.steps
            )
            # The recipe stores the content hash of every reference. When one is
            # missing, its step must report reference_missing instead.
            references_resolved = all(
                reference_ref in reference_frames
                for reference_ref in _reference_refs(
                    compiled.action, enabled_only=True
                )
            )
            if references_resolved and any(
                step_type in {"align_reference_ecc", "connected_components"}
                for step_type in compiled_step_types
            ):
                recipe = build_industrial_action_execution_recipe(
                    run_id=resolved_run_id,
                    action=compiled.action,
                    compiled_pipeline_spec=spec,
                    source_input=frame_input,
                    reference_inputs=reference_frames,
                )
                execution_recipes[action.action_id] = recipe.to_dict()
                if "connected_components" in compiled_step_types:
                    industrial = dict(frame.data.get("industrial", {}) or {})
                    industrial["component_evidence_context"] = (
                        _component_evidence_context_seed(
                            frame_input,
                            recipe_root=recipe.root_node_id,
                            recipe_hash=recipe.recipe_hash,
                        )
                    )
                    frame.data["industrial"] = industrial
            final_frame, trace = run_pipeline_on_frame_traced(
                frame,
                spec,
                panel=None,
            )
            registration_material = final_frame.data.get(
                INDUSTRIAL_REGISTRATION_MATERIAL_KEY
            )
            if isinstance(registration_material, Mapping):
                aligned_image = registration_material.get("aligned_image")
                valid_overlap = registration_material.get("valid_overlap_mask")
                if aligned_image is not None:
                    evidence_materials.setdefault(action.action_id, {}).update(
                        {
                            "aligned_image": aligned_image,
                            "valid_overlap_mask": valid_overlap,
                        }
                    )
            component_material = final_frame.data.get(
                INDUSTRIAL_COMPONENT_MATERIAL_KEY
            )
            if isinstance(component_material, Mapping):
                component_mask = component_material.get("component_mask")
                component_source = component_material.get("component_source_image")
                if component_mask is not None:
                    evidence_materials.setdefault(action.action_id, {}).update(
                        {
                            "component_mask": component_mask,
                            "component_source_image": component_source,
                        }
                    )
            traces.append(
                {
                    "action_id": action.action_id,
                    "source": source_provenance,
                    "references": reference_inputs,
                    "bindings": [dict(item) for item in compiled.bindings],
                    "spatial": compiled.spatial.to_dict(),
                    "steps": _trace_payload(trace),
                }
            )
            outputs[action.action_id] = {
                "metrics": strip_runtime_resources(final_frame.metrics),
                "data": strip_runtime_resources(final_frame.data),
                "artifacts": strip_runtime_resources(final_frame.artifacts),
                "status": final_frame.normalized_status().value,
                "source": source_provenance,
            }
            if final_frame.values is not None and not is_problem_status(final_frame.normalized_status()):
                outputs[action.action_id]["values"] = final_frame.values.to_data()
            if is_problem_status(final_frame.normalized_status()):
                diagnostics.extend(
                    _diagnostics_from_frame_issues(
                        final_frame.issue_data(),
                        plan_id=plan.plan_id,
                        run_id=resolved_run_id,
                        action_id=action.action_id,
                        action_steps=compiled.action.steps,
                    )
                )

        for diagnostic in diagnostics:
            logger.error(
                "industrial.run.diagnostic code=%s plan_id=%s run_id=%s "
                "action_id=%s step_id=%s step_type=%s required=%s found=%s "
                "safe_action=%s",
                diagnostic.code,
                diagnostic.plan_id,
                diagnostic.run_id,
                diagnostic.action_id,
                diagnostic.step_id,
                diagnostic.step_type,
                diagnostic.required,
                diagnostic.found,
                diagnostic.safe_action,
            )
        status = (
            "failed"
            if any(item.severity == "error" for item in diagnostics)
            else "completed"
        )
        if status == "completed" and _has_failed_decision(outputs):
            status = "decision_failed"
        run = IndustrialCvRun(
            run_id=resolved_run_id,
            plan_id=plan.plan_id,
            status=status,
            diagnostics=tuple(diagnostics),
            inputs=tuple(used_inputs.values()),
            outputs=outputs,
            traces=tuple(traces),
            execution_recipes=execution_recipes,
        )
        return IndustrialCvPlanRunResult(
            plan=plan,
            run=run,
            inputs=inputs,
            evidence_materials=evidence_materials,
        )


def _trace_payload(trace: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # Typed port inspection also embeds previews inside output_payloads. Live
    # Qt images are not run metadata; evidence pixels have separate artifacts.
    def metadata(value):
        if isinstance(value, dict):
            row = {key: metadata(item) for key, item in value.items() if key not in {"qimg", "preview_qimg"}}
            if "qimg" in value or "preview_qimg" in value:
                row["has_preview"] = value.get("qimg") is not None or value.get("preview_qimg") is not None
            return row
        if isinstance(value, (list, tuple)):
            return [metadata(item) for item in value]
        return value
    return [metadata(dict(item)) for item in trace or []]


def _diagnostics_from_frame_issues(
    issues: list[dict[str, Any]],
    *,
    plan_id: str,
    run_id: str,
    action_id: str,
    action_steps: tuple[Any, ...],
) -> list[IndustrialDiagnostic]:
    diagnostics: list[IndustrialDiagnostic] = []
    for issue in issues or []:
        code = str(issue.get("code") or "industrial_runtime_error")
        step_type = str(issue.get("source") or "")
        details = dict(issue.get("details", {}) or {})
        required, found, safe_action = _runtime_diagnostic_guidance(
            code,
            step_type=step_type,
            details=details,
        )
        diagnostics.append(
            IndustrialDiagnostic(
                code=code,
                message=str(issue.get("message") or "Industrial CV runtime error."),
                severity="error",
                plan_id=plan_id,
                run_id=run_id,
                action_id=action_id,
                step_id=_step_id_for_type(action_steps, step_type),
                step_type=step_type,
                required=required,
                found=found,
                safe_action=safe_action,
                details=details,
            )
        )
    return diagnostics


def _runtime_diagnostic_guidance(
    code: str,
    *,
    step_type: str,
    details: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], str]:
    explicit_required = details.get("required")
    explicit_found = details.get("found")
    explicit_safe_action = str(details.get("safe_action") or "").strip()
    if isinstance(explicit_required, Mapping):
        required = dict(explicit_required)
    else:
        required = _runtime_required(code)
    if isinstance(explicit_found, Mapping):
        found = dict(explicit_found)
    else:
        found = _runtime_found(code, step_type=step_type, details=details)
    return required, found, explicit_safe_action or _runtime_safe_action(code)


def _runtime_required(code: str) -> dict[str, Any]:
    return {
        "registration_low_texture": {
            "registration_input": "textured source and reference images"
        },
        "registration_non_converged": {
            "registration": "ECC convergence within configured iterations"
        },
        "registration_low_correlation": {
            "correlation": "at or above min_correlation"
        },
        "registration_low_overlap": {
            "overlap_ratio": "at or above min_overlap_ratio"
        },
        "registration_transform_out_of_bounds": {
            "transform": "inside configured translation/rotation/scale/shear bounds"
        },
        "registration_shape_mismatch": {
            "geometry": "equal source and reference dimensions"
        },
        "industrial_mask_required": {"prior_output": "mask"},
        "industrial_contours_required": {"prior_output": "contours"},
        "industrial_measurement_required": {"prior_output": "measurement"},
        "industrial_decision_required": {"prior_output": "decision"},
        "missing_world_transform": {
            "spatial_contract": "mm_per_pixel or world_transform"
        },
        "invalid_world_transform": {
            "world_transform": "finite invertible 3x3 transform"
        },
        "ambiguous_contour_selection": {
            "selection_policy": "largest, all, or one unambiguous contour"
        },
        "point_outside_image": {"point": "inside the current image bounds"},
        "invalid_tolerance_spec": {
            "tolerance": "finite nominal and non-negative bounds"
        },
        "missing_dependency": {"runtime_dependency": "installed and importable"},
        "invalid_action_contract": {
            "step_contract": "valid Industrial step inputs and parameters"
        },
    }.get(code, {"runtime_step": "successful Industrial execution"})


def _runtime_found(
    code: str,
    *,
    step_type: str,
    details: Mapping[str, Any],
) -> dict[str, Any]:
    found = {
        "issue_code": code,
        "step_type": step_type,
    }
    if details:
        found["details"] = dict(details)
    return found


def _runtime_safe_action(code: str) -> str:
    return {
        "registration_low_texture": (
            "Use a textured inspection region or a more suitable registration target."
        ),
        "registration_non_converged": (
            "Verify the reference/current pair and adjust the explicit initializer or iteration bound."
        ),
        "registration_low_correlation": (
            "Verify reference identity and image quality; do not accept this transform."
        ),
        "registration_low_overlap": (
            "Use a closer acquisition pose or widen only a justified transform bound."
        ),
        "registration_transform_out_of_bounds": (
            "Inspect acquisition drift; change bounds only when the process tolerance permits it."
        ),
        "registration_shape_mismatch": (
            "Provide source and reference images with exactly matching dimensions."
        ),
        "industrial_mask_required": (
            "Add or repair a preceding Industrial mask-producing step, then rerun."
        ),
        "industrial_contours_required": (
            "Add or repair a preceding contour-producing step, then rerun."
        ),
        "industrial_measurement_required": (
            "Add or repair a preceding measurement step, then rerun."
        ),
        "industrial_decision_required": (
            "Add or repair a preceding decision step before terminal output."
        ),
        "missing_world_transform": (
            "Configure and verify calibration before using millimeter units."
        ),
        "invalid_world_transform": (
            "Replace the calibration with a finite invertible transform and rerun."
        ),
        "ambiguous_contour_selection": (
            "Choose an explicit contour selection policy and rerun."
        ),
        "point_outside_image": (
            "Move the point inside the current image bounds and rerun."
        ),
        "invalid_tolerance_spec": (
            "Correct nominal and tolerance values, then rerun."
        ),
        "missing_dependency": (
            "Install the reported runtime dependency and rerun the plan."
        ),
        "invalid_action_contract": (
            "Correct the reported Industrial step inputs or parameters, then rerun."
        ),
    }.get(
        code,
        "Correct the reported Industrial runtime condition, then rerun the plan.",
    )


def _step_id_for_type(action_steps: tuple[Any, ...], step_type: str) -> str:
    matches = [
        str(getattr(step, "id", "") or "")
        for step in action_steps
        if str(getattr(step, "step_type", "") or "") == step_type
    ]
    return matches[0] if len(matches) == 1 else ""


def _has_failed_decision(outputs: dict[str, Any]) -> bool:
    for output in outputs.values():
        industrial = dict(dict(output or {}).get("data", {}) or {}).get("industrial")
        if not isinstance(industrial, dict):
            continue
        for decision in industrial.get("decisions", []) or []:
            if isinstance(decision, dict) and decision.get("passed") is False:
                return True
    return False


def _reference_refs(action, *, enabled_only: bool = False) -> tuple[str, ...]:
    refs: list[str] = []
    for step in action.steps:
        if enabled_only and not step.enabled:
            continue
        if str(step.step_type or "").strip() not in {
            "align_reference_ecc",
            "reference_diff",
            "template_match",
        }:
            continue
        reference_ref = str(step.params.get("reference_ref") or "").strip()
        if reference_ref and reference_ref not in refs:
            refs.append(reference_ref)
    return tuple(refs)


def _component_evidence_context_seed(
    frame_input,
    *,
    recipe_root: str,
    recipe_hash: str,
) -> dict[str, Any]:
    metadata = dict(getattr(frame_input, "metadata", {}) or {})
    presentation_id = str(metadata.get("input_presentation_id") or "").strip()
    material_revision = _optional_nonnegative_int(
        metadata.get("material_revision")
    )
    return {
        "schema_version": 1,
        "canonical_source_ref": str(
            metadata.get("canonical_source_ref") or frame_input.source_ref
        ),
        "source_revision": _optional_nonnegative_int(
            metadata.get("source_revision")
        )
        or 0,
        "context_revision": _optional_nonnegative_int(
            metadata.get("context_revision")
        )
        or 0,
        "input_presentation_id": presentation_id or None,
        "material_revision": material_revision,
        "intensity_source_ref": frame_input.source_ref,
        "intensity_source_revision": str(frame_input.content_hash),
        "execution_recipe_root": str(recipe_root),
        "execution_recipe_hash": str(recipe_hash),
    }


def _optional_nonnegative_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        normalized = int(value)
    except (TypeError, ValueError):
        return None
    return normalized if normalized >= 0 else None


def _safe_name(value: str) -> str:
    cleaned = "".join(char if char.isalnum() or char in {"-", "_"} else "_" for char in value)
    return cleaned.strip("_") or "plan"
