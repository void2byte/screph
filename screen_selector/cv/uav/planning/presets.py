from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from ..domain.actions import UavActionStep, UavMissionAction
from ..domain.plans import UavCvPlan
from ..domain.task_card import UavTaskCard
from .validator import UavPlanValidationError, validate_uav_plan


@dataclass(frozen=True)
class UavPresetDefinition:
    preset_id: str
    display_name: str
    target_type_ids: tuple[str, ...]
    step_types: tuple[str, ...]
    required_inputs: tuple[str, ...]
    has_side_effects: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "preset_id": self.preset_id,
            "display_name": self.display_name,
            "target_type_ids": list(self.target_type_ids),
            "step_types": list(self.step_types),
            "required_inputs": list(self.required_inputs),
            "has_side_effects": self.has_side_effects,
            "agent_draft_available": not self.has_side_effects,
        }


class UavPresetBuildError(ValueError):
    def __init__(
        self,
        message: str,
        *,
        code: str = "invalid_preset_request",
        details: Mapping[str, Any] | None = None,
    ) -> None:
        self.code = str(code or "invalid_preset_request")
        self.details = dict(details or {})
        super().__init__(str(message or "UAV preset build failed."))


_DETECTION_TARGETS = (
    "OBJECT_CANDIDATE",
    "VEHICLE",
    "PERSON",
    "BUILDING",
    "ROAD",
    "WATER",
    "VEGETATION",
)

_PRESETS = (
    UavPresetDefinition(
        preset_id="detect_objects_in_frame",
        display_name="Detect Objects In Frame",
        target_type_ids=_DETECTION_TARGETS,
        step_types=("uav_roi_extract", "detect_objects", "map_to_markup"),
        required_inputs=("source_frame",),
    ),
    UavPresetDefinition(
        preset_id="segment_aoi_in_frame",
        display_name="Segment AOI In Frame",
        target_type_ids=("AOI",),
        step_types=("uav_roi_extract", "segment_regions", "map_to_markup"),
        required_inputs=("source_frame",),
    ),
    UavPresetDefinition(
        preset_id="detect_change_region_pair",
        display_name="Detect Change Region Between Frames",
        target_type_ids=("CHANGE_REGION",),
        step_types=("uav_roi_extract", "detect_changes", "map_to_markup"),
        required_inputs=(
            "reference_frame",
            "current_frame",
            "reference_timestamp_ms",
            "current_timestamp_ms",
        ),
    ),
)
_PRESET_BY_ID = {item.preset_id: item for item in _PRESETS}


def list_uav_presets() -> tuple[UavPresetDefinition, ...]:
    return _PRESETS


def get_uav_preset(preset_id: str) -> UavPresetDefinition:
    normalized = str(preset_id or "").strip()
    definition = _PRESET_BY_ID.get(normalized)
    if definition is None:
        raise UavPresetBuildError(
            f"Unknown UAV preset: {normalized!r}.",
            code="unknown_preset",
            details={"preset_id": normalized},
        )
    return definition


def build_uav_preset(
    task_card: UavTaskCard,
    *,
    preset_id: str,
    options: Mapping[str, Any] | None = None,
) -> UavCvPlan:
    if not isinstance(task_card, UavTaskCard):
        raise TypeError("build_uav_preset requires a UavTaskCard.")
    definition = get_uav_preset(preset_id)
    if definition.has_side_effects:
        raise UavPresetBuildError(
            f"UAV preset {definition.preset_id!r} declares side effects.",
            code="preset_side_effect_not_allowed",
        )
    if task_card.target_type not in definition.target_type_ids:
        raise UavPresetBuildError(
            f"UAV preset {definition.preset_id!r} cannot produce "
            f"target type {task_card.target_type!r}.",
            code="preset_target_type_mismatch",
            details={
                "target_type": task_card.target_type,
                "expected_target_types": list(definition.target_type_ids),
            },
        )
    resolved_options = dict(options or {})
    params = resolved_options.get("params") or {}
    if not isinstance(params, Mapping):
        raise UavPresetBuildError(
            "UAV preset params must be an object.",
            code="preset_options_invalid",
        )
    steps: list[UavActionStep] = []
    if task_card.roi:
        steps.append(
            UavActionStep(
                id="roi_extract",
                step_type="uav_roi_extract",
                params={
                    key: task_card.roi[key]
                    for key in ("x", "y", "width", "height")
                },
            )
        )
    if definition.preset_id == "detect_objects_in_frame":
        target_class = _target_class(task_card.target_type)
        detect_params = {
            "backend": "threshold_blobs",
            "classes": str(resolved_options.get("classes") or target_class),
            **_step_params(params, "detect_objects"),
        }
        steps.append(
            UavActionStep(
                id="detect_objects",
                step_type="detect_objects",
                params=detect_params,
            )
        )
        action_type = "detect_objects"
    elif definition.preset_id == "segment_aoi_in_frame":
        steps.append(
            UavActionStep(
                id="segment_regions",
                step_type="segment_regions",
                params={
                    "method": "threshold",
                    **_step_params(params, "segment_regions"),
                },
            )
        )
        action_type = "segment_aoi"
    elif definition.preset_id == "detect_change_region_pair":
        pair = task_card.temporal_frame_pair
        if pair is None:
            raise UavPresetBuildError(
                "UAV change-region preset requires temporal_frame_pair.",
                code="temporal_frame_pair_missing",
            )
        steps.append(
            UavActionStep(
                id="detect_changes",
                step_type="detect_changes",
                params={
                    "neighbor": "previous",
                    "mean_absdiff_min": 1.0,
                    "max_absdiff_min": 20.0,
                    "histogram_correlation_max": 0.99,
                    "pixel_absdiff_min": 20,
                    **_step_params(params, "detect_changes"),
                    "expected_reference_frame_ref": pair.reference_frame_ref,
                    "expected_current_frame_ref": pair.current_frame_ref,
                    "expected_reference_timestamp_ms": pair.reference_timestamp_ms,
                    "expected_current_timestamp_ms": pair.current_timestamp_ms,
                },
            )
        )
        action_type = "detect_changes"
    else:
        raise UavPresetBuildError(
            f"Unsupported UAV preset: {definition.preset_id!r}.",
            code="unknown_preset",
        )
    steps.append(
        UavActionStep(
            id="map_to_markup",
            step_type="map_to_markup",
            params=_step_params(params, "map_to_markup"),
        )
    )
    plan = UavCvPlan(
        plan_id=str(resolved_options.get("plan_id") or f"{task_card.task_id}-plan"),
        mission_id=str(
            resolved_options.get("mission_id") or f"{task_card.task_id}-analysis"
        ),
        source_bundle=task_card.source_bundle,
        actions=(
            UavMissionAction(
                action_id=str(
                    resolved_options.get("action_id")
                    or f"{task_card.task_id}-action"
                ),
                action_type=action_type,
                source_ref=task_card.source_ref,
                roi=dict(task_card.roi),
                preconditions=(
                    ("frame_sequence_available", "frame_time_required")
                    if task_card.temporal_frame_pair is not None
                    else ()
                ),
                steps=tuple(steps),
            ),
        ),
        metadata={
            "preset_id": definition.preset_id,
            "preset_required_inputs": list(definition.required_inputs),
            "preset_step_types": [step.step_type for step in steps],
            "generated_by": "uav_preset_builder",
            **(
                {"temporal_frame_pair": task_card.temporal_frame_pair.to_dict()}
                if task_card.temporal_frame_pair is not None
                else {}
            ),
        },
    )
    try:
        validate_uav_plan(plan)
    except UavPlanValidationError as exc:
        diagnostic = exc.diagnostics[0] if exc.diagnostics else None
        raise UavPresetBuildError(
            str(exc),
            code=str(diagnostic.code if diagnostic else "invalid_preset_plan"),
            details=diagnostic.to_dict() if diagnostic else {},
        ) from exc
    return plan


def _step_params(params: Mapping[str, Any], step_type: str) -> dict[str, Any]:
    value = params.get(step_type) or {}
    if not isinstance(value, Mapping):
        raise UavPresetBuildError(
            f"UAV preset params[{step_type!r}] must be an object.",
            code="preset_options_invalid",
        )
    return dict(value)


def _target_class(target_type: str) -> str:
    return {
        "VEHICLE": "vehicle",
        "PERSON": "person",
        "BUILDING": "building",
        "ROAD": "road",
        "WATER": "water",
        "VEGETATION": "vegetation",
    }.get(str(target_type or ""), "object")
