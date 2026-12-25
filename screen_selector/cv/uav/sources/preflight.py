from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ..domain.calibration import UavCameraCalibrationBundle
from ..domain.diagnostics import UavDiagnostic
from ..domain.plans import UavCvPlan
from ..domain.sources import UavInputBundle, UavSourceBundle
from ..domain.telemetry import UavTelemetryBundle
from ..steps.groups import UAV_GEO_REQUIRED_STEP_TYPES
from ..planning.validator import validate_uav_plan


@dataclass(frozen=True)
class UavPreflightReport:
    status: str
    diagnostics: tuple[UavDiagnostic, ...]
    source_bundle_summary: dict[str, Any]
    input_summary: dict[str, Any]
    telemetry_summary: dict[str, Any]
    calibration_summary: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "diagnostics": [item.to_dict() for item in self.diagnostics],
            "source_bundle": dict(self.source_bundle_summary),
            "inputs": dict(self.input_summary),
            "telemetry": dict(self.telemetry_summary),
            "calibration": dict(self.calibration_summary),
        }


def preflight_uav_inputs(
    inputs: UavInputBundle | None = None,
    source_bundle: UavSourceBundle | Mapping[str, Any] | None = None,
    *,
    plan: UavCvPlan | Mapping[str, Any] | None = None,
    telemetry: UavTelemetryBundle | Mapping[str, Any] | None = None,
    calibration: UavCameraCalibrationBundle | Mapping[str, Any] | None = None,
    require_frame_time: bool | None = None,
    require_geo_transform: bool | None = None,
    require_telemetry: bool | None = None,
    require_calibration: bool | None = None,
    max_telemetry_time_gap_ms: float | None = None,
    allow_side_effect_steps: bool = False,
) -> UavPreflightReport:
    resolved_plan = _coerce_plan(plan)
    resolved_source = _coerce_source_bundle(
        source_bundle if source_bundle is not None else getattr(resolved_plan, "source_bundle", None)
    )
    resolved_telemetry = _coerce_telemetry_bundle(telemetry)
    resolved_calibration = _coerce_calibration_bundle(calibration)
    diagnostics: list[UavDiagnostic] = []
    if resolved_calibration is not None and resolved_calibration.metadata.get("camera_profile") is not None:
        from camera_calibration.application.binding_sources import uav_input_identity
        from camera_calibration.persistence.codec import profile_from_dict
        try:
            profile = profile_from_dict(resolved_calibration.metadata["camera_profile"])
            expected_intrinsics = dict(fx=profile.K[0][0], fy=profile.K[1][1], cx=profile.K[0][2], cy=profile.K[1][2])
            if (resolved_calibration.calibration_id != profile.digest
                    or resolved_calibration.camera_model != profile.model
                    or resolved_calibration.image_size != {"width": profile.image_size[0], "height": profile.image_size[1]}
                    or resolved_calibration.intrinsics != expected_intrinsics
                    or resolved_calibration.distortion != {"model": profile.model, "coeffs": list(profile.D)}):
                raise ValueError("UAV calibration adapter differs from its exact optical profile")
            if inputs is not None:
                digest, size = uav_input_identity(inputs)
                if resolved_calibration.source_ref != "uav-inputs:" + digest or size != profile.image_size:
                    raise ValueError("UAV input content/geometry differs from the optical source binding")
        except (ValueError, TypeError, KeyError) as exc:
            diagnostics.append(UavDiagnostic(code="camera_calibration_source_mismatch",
                message=str(exc), severity="error"))

    if resolved_plan is not None:
        diagnostics.extend(
            validate_uav_plan(
                resolved_plan,
                allow_side_effect_steps=allow_side_effect_steps,
                raise_on_error=False,
            )
        )

    if inputs is None:
        diagnostics.append(
            UavDiagnostic(
                code="uav_inputs_missing",
                message="UAV preflight requires an explicit input bundle.",
                severity="error",
            )
        )
    elif not isinstance(inputs, UavInputBundle):
        raise TypeError("UAV preflight inputs must be a UavInputBundle.")

    required_refs = _required_source_refs(inputs, resolved_source, resolved_plan)
    input_refs = set(inputs.source_refs()) if inputs is not None else set()
    missing_refs = tuple(ref for ref in required_refs if ref not in input_refs)
    if missing_refs:
        diagnostics.append(
            UavDiagnostic(
                code="source_media_missing",
                message="UAV preflight is missing input frames for source refs: "
                + ", ".join(missing_refs)
                + ".",
                severity="error",
                details={"source_refs": list(missing_refs)},
            )
        )

    frame_time_required = _resolve_frame_time_required(
        require_frame_time,
        resolved_source,
        resolved_plan,
        inputs,
    )
    if frame_time_required and inputs is not None:
        missing_frame_time = _missing_frame_time_refs(inputs, required_refs, resolved_source)
        if missing_frame_time:
            diagnostics.append(
                UavDiagnostic(
                    code="frame_time_missing",
                    message="UAV preflight requires explicit frame time for source refs: "
                    + ", ".join(missing_frame_time)
                    + ".",
                    severity="error",
                    details={"source_refs": list(missing_frame_time)},
                )
            )

    geo_required = _resolve_geo_required(require_geo_transform, resolved_source, resolved_plan)
    if geo_required and inputs is not None and not _has_geo_transform(inputs, resolved_source):
        diagnostics.append(
            UavDiagnostic(
                code="geo_transform_missing",
                message=(
                    "UAV preflight requires an explicit geo transform contract; "
                    "image-only fallback is not allowed."
                ),
                severity="error",
                details={"source_refs": list(required_refs or inputs.source_refs())},
            )
        )

    telemetry_required = _resolve_contract_required(
        require_telemetry,
        resolved_source,
        "has_telemetry_contract",
        resolved_plan,
        {"georeference_frame", "project_to_ground"},
    )
    if telemetry_required and not _has_telemetry(inputs, resolved_source, resolved_telemetry):
        diagnostics.append(
            UavDiagnostic(
                code="telemetry_missing",
                message="UAV preflight requires explicit telemetry metadata.",
                severity="error",
            )
        )
    if inputs is not None and resolved_telemetry is not None:
        diagnostics.extend(
            _telemetry_sync_diagnostics(
                inputs,
                required_refs,
                resolved_telemetry,
                max_telemetry_time_gap_ms=max_telemetry_time_gap_ms,
            )
        )

    calibration_required = _resolve_contract_required(
        require_calibration,
        resolved_source,
        "has_calibration_contract",
        resolved_plan,
        {"georeference_frame", "project_to_ground"},
    )
    if calibration_required and not _has_calibration(
        inputs,
        resolved_source,
        resolved_calibration,
    ):
        diagnostics.append(
            UavDiagnostic(
                code="camera_calibration_missing",
                message="UAV preflight requires explicit camera calibration metadata.",
                severity="error",
            )
        )

    result = tuple(diagnostics)
    return UavPreflightReport(
        status="blocked" if any(item.severity == "error" for item in result) else "ok",
        diagnostics=result,
        source_bundle_summary=_source_bundle_summary(resolved_source),
        input_summary=_input_summary(inputs),
        telemetry_summary=_telemetry_summary(resolved_telemetry),
        calibration_summary=_calibration_summary(resolved_calibration),
    )


def _coerce_plan(plan: UavCvPlan | Mapping[str, Any] | None) -> UavCvPlan | None:
    if plan is None:
        return None
    if isinstance(plan, UavCvPlan):
        return plan
    if isinstance(plan, Mapping):
        return UavCvPlan.from_dict(dict(plan))
    raise TypeError("UAV preflight plan must be a UavCvPlan or mapping.")


def _coerce_source_bundle(
    source_bundle: UavSourceBundle | Mapping[str, Any] | None,
) -> UavSourceBundle | None:
    if source_bundle is None:
        return None
    if isinstance(source_bundle, UavSourceBundle):
        return source_bundle
    if isinstance(source_bundle, Mapping):
        return UavSourceBundle.from_dict(dict(source_bundle))
    raise TypeError("UAV preflight source_bundle must be a UavSourceBundle or mapping.")


def _coerce_telemetry_bundle(
    telemetry: UavTelemetryBundle | Mapping[str, Any] | None,
) -> UavTelemetryBundle | None:
    if telemetry is None:
        return None
    if isinstance(telemetry, UavTelemetryBundle):
        return telemetry
    if isinstance(telemetry, Mapping):
        return UavTelemetryBundle.from_dict(dict(telemetry))
    raise TypeError("UAV preflight telemetry must be a UavTelemetryBundle or mapping.")


def _coerce_calibration_bundle(
    calibration: UavCameraCalibrationBundle | Mapping[str, Any] | None,
) -> UavCameraCalibrationBundle | None:
    if calibration is None:
        return None
    if isinstance(calibration, UavCameraCalibrationBundle):
        return calibration
    if isinstance(calibration, Mapping):
        return UavCameraCalibrationBundle.from_dict(dict(calibration))
    raise TypeError(
        "UAV preflight calibration must be a UavCameraCalibrationBundle or mapping."
    )


def _required_source_refs(
    inputs: UavInputBundle | None,
    source_bundle: UavSourceBundle | None,
    plan: UavCvPlan | None,
) -> tuple[str, ...]:
    refs: list[str] = []
    if source_bundle is not None:
        refs.extend(str(ref or "").strip() for ref in source_bundle.media_refs)
    if plan is not None:
        refs.extend(
            str(action.source_ref or "").strip()
            for action in plan.actions
            if str(action.source_ref or "").strip()
        )
    if not refs and inputs is not None:
        refs.extend(inputs.source_refs())
    return tuple(dict.fromkeys(ref for ref in refs if ref))


def _resolve_frame_time_required(
    requested: bool | None,
    source_bundle: UavSourceBundle | None,
    plan: UavCvPlan | None,
    inputs: UavInputBundle | None,
) -> bool:
    if requested is not None:
        return bool(requested)
    if source_bundle is not None and source_bundle.source_kind == "frame_sequence":
        return True
    if source_bundle is not None and source_bundle.has_frame_time_contract():
        return True
    if plan is not None:
        return _plan_has_step_type(plan, {"track_objects"})
    return bool(inputs is not None and len(inputs.source_refs()) > 1)


def _resolve_geo_required(
    requested: bool | None,
    source_bundle: UavSourceBundle | None,
    plan: UavCvPlan | None,
) -> bool:
    if requested is not None:
        return bool(requested)
    if source_bundle is not None:
        return True
    if plan is not None:
        return _plan_has_step_type(plan, UAV_GEO_REQUIRED_STEP_TYPES)
    return False


def _resolve_contract_required(
    requested: bool | None,
    source_bundle: UavSourceBundle | None,
    contract_method: str,
    plan: UavCvPlan | None,
    step_types: set[str],
) -> bool:
    if requested is not None:
        return bool(requested)
    if plan is not None and _plan_has_step_type(plan, step_types):
        return True
    if source_bundle is None:
        return False
    has_contract = getattr(source_bundle, contract_method)
    return bool(has_contract())


def _missing_frame_time_refs(
    inputs: UavInputBundle,
    refs: tuple[str, ...],
    source_bundle: UavSourceBundle | None,
) -> tuple[str, ...]:
    if source_bundle is not None and source_bundle.has_frame_time_contract():
        return ()
    checked_refs = refs or inputs.source_refs()
    return tuple(
        ref
        for ref in checked_refs
        if (frame := inputs.get(ref)) is not None and frame.timestamp_ms is None
    )


def _has_geo_transform(
    inputs: UavInputBundle,
    source_bundle: UavSourceBundle | None,
) -> bool:
    if source_bundle is not None and source_bundle.has_geo_transform_contract():
        return True
    return any(bool(frame.geo_transform) for frame in inputs.frames.values())


def _has_telemetry(
    inputs: UavInputBundle | None,
    source_bundle: UavSourceBundle | None,
    telemetry: UavTelemetryBundle | None,
) -> bool:
    if telemetry is not None and telemetry.samples:
        return True
    if source_bundle is not None and source_bundle.has_telemetry_contract():
        return True
    if inputs is None:
        return False
    return any(bool(frame.telemetry) for frame in inputs.frames.values())


def _telemetry_sync_diagnostics(
    inputs: UavInputBundle,
    refs: tuple[str, ...],
    telemetry: UavTelemetryBundle,
    *,
    max_telemetry_time_gap_ms: float | None,
) -> tuple[UavDiagnostic, ...]:
    try:
        max_gap = float(max_telemetry_time_gap_ms or 0.0)
    except (TypeError, ValueError) as exc:
        raise ValueError("UAV telemetry max time gap must be numeric.") from exc
    if max_gap < 0.0:
        raise ValueError("UAV telemetry max time gap must be non-negative.")

    start_ms, end_ms = telemetry.time_range_ms
    lower_bound = start_ms - max_gap
    upper_bound = end_ms + max_gap
    checked_refs = refs or inputs.source_refs()
    missing_timestamp_refs: list[str] = []
    out_of_range_frames: list[dict[str, Any]] = []
    for ref in checked_refs:
        frame = inputs.get(ref)
        if frame is None:
            continue
        if frame.timestamp_ms is None:
            missing_timestamp_refs.append(ref)
            continue
        timestamp_ms = float(frame.timestamp_ms)
        if timestamp_ms < lower_bound or timestamp_ms > upper_bound:
            nearest_delta = (
                start_ms - timestamp_ms
                if timestamp_ms < start_ms
                else timestamp_ms - end_ms
            )
            out_of_range_frames.append(
                {
                    "source_ref": ref,
                    "timestamp_ms": timestamp_ms,
                    "nearest_delta_ms": nearest_delta,
                }
            )
    if not missing_timestamp_refs and not out_of_range_frames:
        return ()
    return (
        UavDiagnostic(
            code="telemetry_sync_invalid",
            message=(
                "UAV preflight could not sync frame timestamps to telemetry range "
                f"{start_ms:g}..{end_ms:g} ms."
            ),
            severity="error",
            details={
                "time_range_ms": [start_ms, end_ms],
                "max_telemetry_time_gap_ms": max_gap,
                "missing_timestamp_refs": list(missing_timestamp_refs),
                "out_of_range_frames": out_of_range_frames,
            },
        ),
    )


def _has_calibration(
    inputs: UavInputBundle | None,
    source_bundle: UavSourceBundle | None,
    calibration: UavCameraCalibrationBundle | None,
) -> bool:
    if calibration is not None:
        return True
    if source_bundle is not None and source_bundle.has_calibration_contract():
        return True
    if inputs is None:
        return False
    return any(bool(frame.calibration) for frame in inputs.frames.values())


def _plan_has_step_type(plan: UavCvPlan, step_types: set[str]) -> bool:
    return any(
        str(step.step_type or "").strip() in step_types
        for action in plan.actions
        for step in action.steps
    )


def _source_bundle_summary(source_bundle: UavSourceBundle | None) -> dict[str, Any]:
    if source_bundle is None:
        return {"available": False}
    return {
        "available": True,
        "source_id": source_bundle.source_id,
        "source_kind": source_bundle.source_kind,
        "media_count": len(source_bundle.media_refs),
        "frame_index_ref": source_bundle.frame_index_ref,
        "telemetry_ref": source_bundle.telemetry_ref,
        "calibration_ref": source_bundle.calibration_ref,
        "geo_transform_ref": source_bundle.geo_transform_ref,
        "has_frame_time_contract": source_bundle.has_frame_time_contract(),
        "has_geo_transform_contract": source_bundle.has_geo_transform_contract(),
    }


def _input_summary(inputs: UavInputBundle | None) -> dict[str, Any]:
    if inputs is None:
        return {"available": False, "frame_count": 0, "source_refs": []}
    return {
        "available": True,
        "frame_count": len(inputs.frames),
        "source_refs": list(inputs.source_refs()),
        "timestamped_frames": sum(
            1 for frame in inputs.frames.values() if frame.timestamp_ms is not None
        ),
        "geo_frames": sum(1 for frame in inputs.frames.values() if frame.geo_transform),
        "telemetry_frames": sum(1 for frame in inputs.frames.values() if frame.telemetry),
        "calibrated_frames": sum(
            1 for frame in inputs.frames.values() if frame.calibration
        ),
    }


def _telemetry_summary(telemetry: UavTelemetryBundle | None) -> dict[str, Any]:
    if telemetry is None:
        return {"available": False, "sample_count": 0}
    return {
        "available": True,
        "telemetry_id": telemetry.telemetry_id,
        "source_ref": telemetry.source_ref,
        "sample_count": len(telemetry.samples),
        "time_range_ms": list(telemetry.time_range_ms),
    }


def _calibration_summary(
    calibration: UavCameraCalibrationBundle | None,
) -> dict[str, Any]:
    if calibration is None:
        return {"available": False}
    return {
        "available": True,
        "calibration_id": calibration.calibration_id,
        "camera_model": calibration.camera_model,
        "image_size": dict(calibration.image_size),
        "valid_for_source_kinds": list(calibration.valid_for_source_kinds),
        "source_ref": calibration.source_ref,
    }
