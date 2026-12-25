from __future__ import annotations

from typing import Any

from ...app_mode import AppMode
from ...methods.core.registry import get_method_by_step_type
from ..domain.diagnostics import UavDiagnostic
from ..domain.plans import UAV_CV_PLAN_SCHEMA, UavCvPlan
from ..domain.sources import UavSourceBundle
from ..steps.groups import (
    UAV_GEO_REQUIRED_STEP_TYPES,
    UAV_TERMINAL_EXPORT_STEP_TYPES,
    UAV_TRACKING_REQUIRED_STEP_TYPES,
)


UAV_SIDE_EFFECT_STEP_TYPES = set(UAV_TERMINAL_EXPORT_STEP_TYPES)

UAV_TRACKING_STEP_TYPES = set(UAV_TRACKING_REQUIRED_STEP_TYPES)
UAV_TELEMETRY_STEP_TYPES = {"georeference_frame", "project_to_ground"}
UAV_GEO_STEP_TYPES = set(UAV_GEO_REQUIRED_STEP_TYPES) - {"georeference_frame"}
UAV_STEP_DEPENDENCIES = {
    "track_objects": {
        "prior_step_types": ("detect_objects",),
        "preconditions": ("detections_available",),
        "resource": "detections",
    },
    "project_to_ground": {
        "prior_step_types": ("detect_objects",),
        "preconditions": ("detections_available",),
        "resource": "detections",
    },
    "export_geojson": {
        "prior_step_types": ("project_to_ground",),
        "preconditions": ("geo_observations_available",),
        "resource": "geo_observations",
    },
    "detect_outlier_frames": {
        "prior_step_types": ("quality_check",),
        "preconditions": ("quality_available",),
        "resource": "quality rows",
    },
    "compute_frame_similarity": {
        "prior_step_types": ("sample_video_frames",),
        "preconditions": ("frame_sequence_available", "multi_frame_context"),
        "resource": "multi-frame sequence context",
    },
    "detect_changes": {
        "prior_step_types": ("sample_video_frames",),
        "preconditions": ("frame_sequence_available", "multi_frame_context"),
        "resource": "multi-frame sequence context",
    },
    "filter_bad_frames": {
        "prior_step_types": ("quality_check", "detect_outlier_frames"),
        "preconditions": ("quality_available", "quality_outliers_available"),
        "resource": "quality rows",
    },
    "select_keyframes": {
        "prior_step_types": ("quality_check", "filter_bad_frames"),
        "preconditions": ("quality_available", "frame_filters_available"),
        "resource": "quality rows",
    },
    "export_kml": {
        "prior_step_types": ("project_to_ground",),
        "preconditions": ("geo_observations_available",),
        "resource": "geo_observations",
    },
    "export_geotiff_raster": {
        "prior_step_types": ("segment_regions",),
        "preconditions": ("segments_available",),
        "resource": "segments or masks",
    },
    "export_cog_raster": {
        "prior_step_types": ("segment_regions",),
        "preconditions": ("segments_available",),
        "resource": "segments or masks",
    },
    "export_stac_static_catalog": {
        "prior_step_types": ("project_to_ground",),
        "preconditions": ("geo_observations_available",),
        "resource": "geo_observations",
    },
    "export_stac_label_catalog": {
        "prior_step_types": ("project_to_ground",),
        "preconditions": ("geo_observations_available",),
        "resource": "geo_observations",
    },
    "export_ml_aoi_catalog": {
        "prior_step_types": ("project_to_ground",),
        "preconditions": ("geo_observations_available",),
        "resource": "geo_observations",
    },
    "export_csv_tables": {
        "prior_step_types": (
            "detect_objects",
            "track_objects",
            "project_to_ground",
            "quality_check",
        ),
        "preconditions": (
            "detections_available",
            "tracks_available",
            "geo_observations_available",
            "quality_available",
        ),
        "resource": "UAV evidence rows",
    },
    "export_terminal_report": {
        "prior_step_types": (
            "detect_objects",
            "track_objects",
            "project_to_ground",
            "quality_check",
        ),
        "preconditions": (
            "detections_available",
            "tracks_available",
            "geo_observations_available",
            "quality_available",
        ),
        "resource": "UAV evidence rows",
    },
    "export_quality_report": {
        "prior_step_types": ("quality_check",),
        "preconditions": ("quality_available",),
        "resource": "quality rows",
    },
    "export_coco_dataset": {
        "prior_step_types": ("detect_objects",),
        "preconditions": ("detections_available",),
        "resource": "image-space detections",
    },
    "export_motchallenge_tracks": {
        "prior_step_types": ("track_objects",),
        "preconditions": ("tracks_available",),
        "resource": "2D AABB tracks",
    },
    "export_dota_obb": {
        "prior_step_types": ("detect_objects",),
        "preconditions": ("detections_available",),
        "resource": "image-space detections",
    },
    "export_visdrone_det": {
        "prior_step_types": ("detect_objects",),
        "preconditions": ("detections_available",),
        "resource": "image-space detections",
    },
    "export_visdrone_mot": {
        "prior_step_types": ("track_objects",),
        "preconditions": ("tracks_available",),
        "resource": "2D AABB tracks",
    },
    "map_to_markup": {
        "prior_step_types": (
            "detect_objects",
            "segment_regions",
            "detect_changes",
            "track_objects",
            "project_to_ground",
            "quality_check",
        ),
        "preconditions": ("uav_evidence_available",),
        "resource": "UAV evidence rows",
    },
}


class UavPlanValidationError(ValueError):
    def __init__(self, diagnostics: tuple[UavDiagnostic, ...]):
        self.diagnostics = diagnostics
        message = diagnostics[0].message if diagnostics else "UAV CV plan is invalid."
        super().__init__(message)


def validate_uav_plan(
    plan: UavCvPlan,
    *,
    allow_side_effect_steps: bool = False,
    raise_on_error: bool = True,
) -> tuple[UavDiagnostic, ...]:
    diagnostics: list[UavDiagnostic] = []
    if plan.cv_mode is not AppMode.UAV:
        diagnostics.append(
            UavDiagnostic(
                code="uav_mode_mismatch",
                message="UAV plan must declare cv_mode='uav'.",
                plan_id=plan.plan_id,
                mission_id=plan.mission_id,
                details={"cv_mode": getattr(plan.cv_mode, "value", plan.cv_mode)},
            )
        )
    if plan.schema_version != UAV_CV_PLAN_SCHEMA:
        diagnostics.append(
            UavDiagnostic(
                code="invalid_uav_action_contract",
                message=f"UAV plan schema_version must be {UAV_CV_PLAN_SCHEMA!r}.",
                plan_id=plan.plan_id,
                mission_id=plan.mission_id,
                details={"schema_version": plan.schema_version},
            )
        )
    if not str(plan.plan_id or "").strip():
        diagnostics.append(
            UavDiagnostic(
                code="invalid_uav_action_contract",
                message="UAV plan_id is required.",
                mission_id=plan.mission_id,
            )
        )
    if not plan.actions:
        diagnostics.append(
            UavDiagnostic(
                code="invalid_uav_action_contract",
                message="UAV plan must contain at least one mission action.",
                plan_id=plan.plan_id,
                mission_id=plan.mission_id,
            )
        )

    source_bundle = plan.source_bundle
    for action in plan.actions:
        if not str(action.action_id or "").strip():
            diagnostics.append(
                UavDiagnostic(
                    code="invalid_uav_action_contract",
                    message="UAV action_id is required.",
                    plan_id=plan.plan_id,
                    mission_id=plan.mission_id,
                )
            )
        if not str(action.action_type or "").strip():
            diagnostics.append(
                UavDiagnostic(
                    code="invalid_uav_action_contract",
                    message="UAV action_type is required.",
                    plan_id=plan.plan_id,
                    mission_id=plan.mission_id,
                    action_id=action.action_id,
                )
            )
        if not str(action.source_ref or "").strip():
            diagnostics.append(
                UavDiagnostic(
                    code="invalid_uav_action_contract",
                    message="UAV action source_ref is required.",
                    plan_id=plan.plan_id,
                    mission_id=plan.mission_id,
                    action_id=action.action_id,
                )
            )
        if not action.steps:
            diagnostics.append(
                UavDiagnostic(
                    code="invalid_uav_action_contract",
                    message="UAV action must contain at least one step.",
                    plan_id=plan.plan_id,
                    mission_id=plan.mission_id,
                    action_id=action.action_id,
                )
            )
        action_preconditions = {
            str(item or "").strip() for item in action.preconditions if str(item or "").strip()
        }
        previous_step_types: set[str] = set()
        for step in action.steps:
            step_type = str(step.step_type or "").strip()
            if not step_type:
                diagnostics.append(
                    UavDiagnostic(
                        code="invalid_uav_action_contract",
                        message="UAV action step_type is required.",
                        plan_id=plan.plan_id,
                        mission_id=plan.mission_id,
                        action_id=action.action_id,
                        step_id=step.id,
                    )
                )
                continue
            if get_method_by_step_type(step_type, cv_mode=AppMode.UAV) is None:
                diagnostics.append(
                    UavDiagnostic(
                        code="uav_step_not_registered",
                        message=f"Step {step_type!r} is not registered for UAV CV mode.",
                        plan_id=plan.plan_id,
                        mission_id=plan.mission_id,
                        action_id=action.action_id,
                        step_id=step.id,
                        step_type=step_type,
                    )
                )
            dependency = UAV_STEP_DEPENDENCIES.get(step_type)
            if dependency and not _dependency_satisfied(
                dependency,
                previous_step_types=previous_step_types,
                action_preconditions=action_preconditions,
            ):
                prior_step_types = tuple(dependency["prior_step_types"])
                preconditions = tuple(dependency["preconditions"])
                diagnostics.append(
                    UavDiagnostic(
                        code="uav_step_dependency_missing",
                        message=(
                            f"UAV step {step_type!r} requires "
                            f"{dependency['resource']} from an earlier step or "
                            "an explicit action precondition."
                        ),
                        plan_id=plan.plan_id,
                        mission_id=plan.mission_id,
                        action_id=action.action_id,
                        step_id=step.id,
                        step_type=step_type,
                        details={
                            "required_prior_step_types": list(prior_step_types),
                            "accepted_preconditions": list(preconditions),
                            "previous_step_types": sorted(previous_step_types),
                        },
                    )
                )
            if (
                step_type in UAV_TRACKING_STEP_TYPES
                and "frame_time_required" not in action_preconditions
                and not source_bundle.has_frame_time_contract()
            ):
                diagnostics.append(
                    UavDiagnostic(
                        code="frame_time_missing",
                        message=(
                            f"UAV step {step_type!r} requires frame time refs; "
                            "provide frame_index_ref or frame_time_required precondition."
                        ),
                        plan_id=plan.plan_id,
                        mission_id=plan.mission_id,
                        action_id=action.action_id,
                        step_id=step.id,
                        step_type=step_type,
                    )
                )
            if (
                step_type in UAV_TELEMETRY_STEP_TYPES
                and _requires_telemetry(step_type, step.params)
                and not _has_telemetry(source_bundle, action.params)
            ):
                diagnostics.append(
                    UavDiagnostic(
                        code="telemetry_missing",
                        message=f"UAV step {step_type!r} requires telemetry contract.",
                        plan_id=plan.plan_id,
                        mission_id=plan.mission_id,
                        action_id=action.action_id,
                        step_id=step.id,
                        step_type=step_type,
                    )
                )
            if (
                step_type in UAV_TELEMETRY_STEP_TYPES
                and _requires_calibration(step_type, step.params)
                and not _has_calibration(source_bundle, action.params)
            ):
                diagnostics.append(
                    UavDiagnostic(
                        code="camera_calibration_missing",
                        message=f"UAV step {step_type!r} requires camera calibration contract.",
                        plan_id=plan.plan_id,
                        mission_id=plan.mission_id,
                        action_id=action.action_id,
                        step_id=step.id,
                        step_type=step_type,
                    )
                )
            if (
                step_type in UAV_GEO_STEP_TYPES
                and not _has_geo_transform(source_bundle, action.params)
            ):
                diagnostics.append(
                    UavDiagnostic(
                        code="geo_transform_missing",
                        message=(
                            f"UAV step {step_type!r} requires an explicit geo transform "
                            "contract; image-only fallback is not allowed."
                        ),
                        plan_id=plan.plan_id,
                        mission_id=plan.mission_id,
                        action_id=action.action_id,
                        step_id=step.id,
                        step_type=step_type,
                    )
                )
            if _has_side_effect(step_type, step.params, action.side_effects) and not allow_side_effect_steps:
                diagnostics.append(
                    UavDiagnostic(
                        code="side_effect_not_allowed",
                        message=(
                            f"UAV step {step_type!r} declares a terminal export/side "
                            "effect, but this run does not allow side-effect steps."
                        ),
                        plan_id=plan.plan_id,
                        mission_id=plan.mission_id,
                        action_id=action.action_id,
                        step_id=step.id,
                        step_type=step_type,
                    )
                )
            previous_step_types.add(step_type)

    result = tuple(diagnostics)
    if raise_on_error and any(item.severity == "error" for item in result):
        raise UavPlanValidationError(result)
    return result


def _requires_telemetry(step_type: str, params: dict[str, Any]) -> bool:
    if step_type == "georeference_frame":
        return bool(params.get("require_telemetry", True))
    return step_type in {"project_to_ground"}


def _requires_calibration(step_type: str, params: dict[str, Any]) -> bool:
    if step_type == "georeference_frame":
        return bool(params.get("require_calibration", True))
    return step_type in {"project_to_ground"}


def _has_side_effect(
    step_type: str,
    params: dict[str, Any],
    action_side_effects: tuple[str, ...],
) -> bool:
    if step_type in UAV_SIDE_EFFECT_STEP_TYPES:
        return True
    if action_side_effects:
        return True
    raw = params.get("side_effect") or params.get("side_effects")
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, (list, tuple, dict)):
        return bool(raw)
    return bool(str(raw or "").strip())


def _dependency_satisfied(
    dependency: dict[str, Any],
    *,
    previous_step_types: set[str],
    action_preconditions: set[str],
) -> bool:
    prior_step_types = {str(item) for item in dependency["prior_step_types"]}
    preconditions = {str(item) for item in dependency["preconditions"]}
    return bool(
        prior_step_types.intersection(previous_step_types)
        or preconditions.intersection(action_preconditions)
    )


def _has_telemetry(source_bundle: UavSourceBundle, action_params: dict[str, Any]) -> bool:
    return bool(
        source_bundle.has_telemetry_contract()
        or action_params.get("telemetry_ref")
        or action_params.get("telemetry")
    )


def _has_calibration(source_bundle: UavSourceBundle, action_params: dict[str, Any]) -> bool:
    return bool(
        source_bundle.has_calibration_contract()
        or action_params.get("calibration_ref")
        or action_params.get("calibration")
    )


def _has_geo_transform(source_bundle: UavSourceBundle, action_params: dict[str, Any]) -> bool:
    return bool(
        source_bundle.has_geo_transform_contract()
        or action_params.get("geo_transform_ref")
        or action_params.get("geo_transform")
        or action_params.get("pixel_to_wgs84")
        or action_params.get("pixel_to_geo")
    )
