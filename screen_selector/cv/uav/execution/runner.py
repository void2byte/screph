from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np

from ...methods.core.types import CVFrame, is_problem_status
from ...pipeline.engine import run_pipeline_on_frame_traced
from ..domain.manifests import utc_now
from ..domain.diagnostics import UavDiagnostic
from ..domain.calibration import UavCameraCalibrationBundle
from ..domain.plans import UavCvPlan
from ..domain.runs import UavCvRun
from ..domain.sources import UavInputBundle
from ..domain.telemetry import UavTelemetryBundle
from ..domain.task_card import UavTemporalFramePair
from ..planning.validator import validate_uav_plan
from ..sources.preflight import UavPreflightReport, preflight_uav_inputs
from ..steps.groups import UAV_GEO_REQUIRED_STEP_TYPES


@dataclass(frozen=True)
class UavCvPlanRunnerConfig:
    allow_side_effect_steps: bool = False


@dataclass(frozen=True)
class UavCvPlanRunResult:
    plan: UavCvPlan
    run: UavCvRun
    preflight: UavPreflightReport

    def to_dict(self) -> dict[str, Any]:
        return {
            "plan": self.plan.to_dict(),
            "run": self.run.to_dict(),
            "preflight": self.preflight.to_dict(),
        }


@dataclass(frozen=True)
class UavCvPlanRunner:
    config: UavCvPlanRunnerConfig = UavCvPlanRunnerConfig()

    def run_plan(
        self,
        plan: UavCvPlan,
        inputs: UavInputBundle,
        *,
        run_id: str = "",
        telemetry: UavTelemetryBundle | Mapping[str, Any] | None = None,
        calibration: UavCameraCalibrationBundle | Mapping[str, Any] | None = None,
        max_telemetry_time_gap_ms: float | None = None,
    ) -> UavCvPlanRunResult:
        if not isinstance(inputs, UavInputBundle):
            raise TypeError("UavCvPlanRunner requires a UavInputBundle.")
        validate_uav_plan(
            plan,
            allow_side_effect_steps=self.config.allow_side_effect_steps,
        )
        resolved_run_id = str(run_id or f"uav_{_safe_name(plan.plan_id)}_000001")
        started_at = utc_now()
        diagnostics: list[UavDiagnostic] = []
        traces: list[dict[str, Any]] = []
        outputs: dict[str, Any] = {}
        used_inputs: dict[str, dict[str, Any]] = {}
        preflight = preflight_uav_inputs(
            inputs,
            source_bundle=plan.source_bundle,
            plan=plan,
            telemetry=telemetry,
            calibration=calibration,
            require_geo_transform=_plan_requires_geo_transform(plan),
            allow_side_effect_steps=self.config.allow_side_effect_steps,
            max_telemetry_time_gap_ms=max_telemetry_time_gap_ms,
        )
        diagnostics.extend(
            _diagnostics_for_run(
                preflight.diagnostics,
                plan_id=plan.plan_id,
                run_id=resolved_run_id,
                mission_id=plan.mission_id,
            )
        )
        diagnostics.extend(
            _temporal_contract_diagnostics(
                plan,
                inputs,
                run_id=resolved_run_id,
            )
        )
        if preflight.diagnostics:
            traces.append(
                {
                    "stage": "preflight",
                    "status": preflight.status,
                    "diagnostics": [
                        item.to_dict()
                        for item in _diagnostics_for_run(
                            preflight.diagnostics,
                            plan_id=plan.plan_id,
                            run_id=resolved_run_id,
                            mission_id=plan.mission_id,
                        )
                    ],
                    "source_bundle": preflight.source_bundle_summary,
                    "inputs": preflight.input_summary,
                    "telemetry": preflight.telemetry_summary,
                    "calibration": preflight.calibration_summary,
                }
            )
        if any(item.severity == "error" for item in diagnostics):
            run = UavCvRun(
                run_id=resolved_run_id,
                plan_id=plan.plan_id,
                status="failed",
                diagnostics=tuple(diagnostics),
                inputs=tuple(frame.provenance() for frame in inputs.frames.values()),
                outputs=outputs,
                traces=tuple(traces),
                started_at=started_at,
                finished_at=utc_now(),
            )
            return UavCvPlanRunResult(plan=plan, run=run, preflight=preflight)

        for action in plan.actions:
            frame_input = inputs.get(action.source_ref)
            if frame_input is None:
                diagnostics.append(
                    UavDiagnostic(
                        code="unsupported_source_adapter",
                        message=(
                            "UAV runner could not resolve action source_ref "
                            f"{action.source_ref!r}."
                        ),
                        severity="error",
                        plan_id=plan.plan_id,
                        run_id=resolved_run_id,
                        mission_id=plan.mission_id,
                        action_id=action.action_id,
                        details={"source_ref": action.source_ref},
                    )
                )
                continue

            source_provenance = frame_input.provenance()
            used_inputs[frame_input.source_ref] = source_provenance
            spec = plan.to_pipeline_spec(action)
            frame = CVFrame.from_roi_image(frame_input.image)
            frame.data["uav"] = {
                "cv_mode": "uav",
                "mission_id": plan.mission_id,
                "plan_id": plan.plan_id,
                "run_id": resolved_run_id,
                "action_id": action.action_id,
                "action_type": action.action_type,
                "source_bundle": plan.source_bundle.to_dict(),
                "frame": source_provenance,
                "telemetry": dict(frame_input.telemetry or {}),
                "calibration": dict(frame_input.calibration or {}),
                "geo_transform": dict(frame_input.geo_transform or {}),
                "preconditions": list(action.preconditions),
                "sequence_context": _sequence_context(
                    inputs,
                    frame_input.source_ref,
                    roi=action.roi,
                ),
            }
            final_frame, trace = run_pipeline_on_frame_traced(frame, spec, panel=None)
            traces.append(
                {
                    "action_id": action.action_id,
                    "source": source_provenance,
                    "source_bundle": plan.source_bundle.to_dict(),
                    "steps": _trace_payload(trace),
                }
            )
            outputs[action.action_id] = {
                "metrics": dict(final_frame.metrics or {}),
                "data": dict(final_frame.data or {}),
                "artifacts": dict(final_frame.artifacts or {}),
                "status": final_frame.normalized_status().value,
                "source": source_provenance,
            }
            if is_problem_status(final_frame.normalized_status()):
                diagnostics.extend(
                    _diagnostics_from_frame_issues(
                        final_frame.issue_data(),
                        plan_id=plan.plan_id,
                        run_id=resolved_run_id,
                        mission_id=plan.mission_id,
                        action_id=action.action_id,
                    )
                )

        status = (
            "failed"
            if any(item.severity == "error" for item in diagnostics)
            else "completed"
        )
        run = UavCvRun(
            run_id=resolved_run_id,
            plan_id=plan.plan_id,
            status=status,
            diagnostics=tuple(diagnostics),
            inputs=tuple(used_inputs.values()),
            outputs=outputs,
            traces=tuple(traces),
            started_at=started_at,
            finished_at=utc_now(),
        )
        return UavCvPlanRunResult(plan=plan, run=run, preflight=preflight)


def _trace_payload(trace: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in trace or []:
        row = {key: value for key, value in dict(item).items() if key != "qimg"}
        row["has_preview"] = item.get("qimg") is not None
        rows.append(row)
    return rows


def _diagnostics_from_frame_issues(
    issues: list[dict[str, Any]],
    *,
    plan_id: str,
    run_id: str,
    mission_id: str,
    action_id: str,
) -> list[UavDiagnostic]:
    diagnostics: list[UavDiagnostic] = []
    for issue in issues or []:
        diagnostics.append(
            UavDiagnostic(
                code=str(issue.get("code") or "uav_runtime_error"),
                message=str(issue.get("message") or "UAV CV runtime error."),
                severity="error",
                plan_id=plan_id,
                run_id=run_id,
                mission_id=mission_id,
                action_id=action_id,
                step_type=str(issue.get("source") or ""),
                details=dict(issue.get("details", {}) or {}),
            )
        )
    return diagnostics


def _diagnostics_for_run(
    diagnostics: tuple[UavDiagnostic, ...],
    *,
    plan_id: str,
    run_id: str,
    mission_id: str,
) -> list[UavDiagnostic]:
    return [
        UavDiagnostic(
            code=item.code,
            message=item.message,
            severity=item.severity,
            plan_id=item.plan_id or plan_id,
            run_id=item.run_id or run_id,
            mission_id=item.mission_id or mission_id,
            action_id=item.action_id,
            step_id=item.step_id,
            step_type=item.step_type,
            details=dict(item.details or {}),
        )
        for item in diagnostics
    ]


def _plan_requires_geo_transform(plan: UavCvPlan) -> bool:
    return any(
        str(step.step_type or "").strip() in UAV_GEO_REQUIRED_STEP_TYPES
        for action in plan.actions
        for step in action.steps
    )


def _temporal_contract_diagnostics(
    plan: UavCvPlan,
    inputs: UavInputBundle,
    *,
    run_id: str,
) -> list[UavDiagnostic]:
    diagnostics: list[UavDiagnostic] = []
    pair_payload = plan.metadata.get("temporal_frame_pair")
    if pair_payload not in (None, ""):
        try:
            pair = UavTemporalFramePair.from_dict(dict(pair_payload))
        except Exception as exc:
            return [
                UavDiagnostic(
                    code="invalid_uav_action_contract",
                    message=f"UAV temporal frame pair is invalid: {exc}",
                    severity="error",
                    plan_id=plan.plan_id,
                    run_id=run_id,
                    mission_id=plan.mission_id,
                )
            ]
        diagnostics.extend(
            _expected_frame_diagnostics(
                plan,
                inputs,
                run_id=run_id,
                expected=(
                    (
                        "reference",
                        pair.reference_frame_ref,
                        pair.reference_timestamp_ms,
                    ),
                    (
                        "current",
                        pair.current_frame_ref,
                        pair.current_timestamp_ms,
                    ),
                ),
            )
        )
    return diagnostics


def _expected_frame_diagnostics(
    plan: UavCvPlan,
    inputs: UavInputBundle,
    *,
    run_id: str,
    expected: tuple[tuple[str, str, float], ...],
) -> list[UavDiagnostic]:
    diagnostics: list[UavDiagnostic] = []
    for role, source_ref, expected_timestamp in expected:
        frame = inputs.get(source_ref)
        if frame is None:
            diagnostics.append(
                UavDiagnostic(
                    code="frame_sequence_missing",
                    message=(
                        f"UAV temporal {role} frame {source_ref!r} is missing "
                        "from the input bundle."
                    ),
                    severity="error",
                    plan_id=plan.plan_id,
                    run_id=run_id,
                    mission_id=plan.mission_id,
                    details={"role": role, "source_ref": source_ref},
                )
            )
            continue
        actual_timestamp = frame.timestamp_ms
        try:
            actual_number = float(actual_timestamp)
        except (TypeError, ValueError):
            actual_number = float("nan")
        if not np.isfinite(actual_number) or abs(
            actual_number - float(expected_timestamp)
        ) > 1e-6:
            diagnostics.append(
                UavDiagnostic(
                    code="frame_time_mismatch",
                    message=(
                        f"UAV temporal {role} frame timestamp does not match "
                        "the plan contract."
                    ),
                    severity="error",
                    plan_id=plan.plan_id,
                    run_id=run_id,
                    mission_id=plan.mission_id,
                    details={
                        "role": role,
                        "source_ref": source_ref,
                        "expected_timestamp_ms": expected_timestamp,
                        "actual_timestamp_ms": actual_timestamp,
                    },
                )
            )
    return diagnostics


def _sequence_contexts(inputs: UavInputBundle) -> dict[str, dict[str, Any]]:
    return {
        source_ref: _sequence_context(inputs, source_ref)
        for source_ref in _temporal_source_refs(inputs)
    }


def _sequence_context(
    inputs: UavInputBundle,
    source_ref: str,
    *,
    roi: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    refs = _temporal_source_refs(inputs)
    if source_ref not in refs:
        return {}
    index = refs.index(source_ref)
    frame = inputs.get(source_ref)
    if frame is None:
        return {}
    previous_frame = inputs.get(refs[index - 1]) if index > 0 else None
    next_frame = inputs.get(refs[index + 1]) if index + 1 < len(refs) else None
    context = {
        "frame_count": len(refs),
        "source_refs": list(refs),
        "current_index": index,
        "current": frame.provenance(),
    }
    if previous_frame is not None:
        context["previous"] = {
            "frame": previous_frame.provenance(),
            "pair_metrics": _frame_pair_metrics(
                previous_frame.image,
                frame.image,
                roi=roi,
            ),
            "timestamp_delta_ms": _timestamp_delta_ms(previous_frame, frame),
        }
    if next_frame is not None:
        context["next"] = {
            "frame": next_frame.provenance(),
            "pair_metrics": _frame_pair_metrics(
                frame.image,
                next_frame.image,
                roi=roi,
            ),
            "timestamp_delta_ms": _timestamp_delta_ms(frame, next_frame),
        }
    return context


def _frame_pair_metrics(
    left: np.ndarray,
    right: np.ndarray,
    *,
    roi: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    left_gray = _gray_float(left)
    right_gray = _gray_float(right)
    if left_gray.shape != right_gray.shape:
        right_gray = cv2.resize(
            right_gray,
            (int(left_gray.shape[1]), int(left_gray.shape[0])),
            interpolation=cv2.INTER_AREA,
        )
    offset_x = 0
    offset_y = 0
    metric_roi = _metric_roi(roi, shape=left_gray.shape)
    if metric_roi is not None:
        offset_x, offset_y, width, height = metric_roi
        left_gray = left_gray[offset_y : offset_y + height, offset_x : offset_x + width]
        right_gray = right_gray[offset_y : offset_y + height, offset_x : offset_x + width]
    diff = cv2.absdiff(left_gray, right_gray)
    left_hist = cv2.calcHist([left_gray.astype(np.uint8)], [0], None, [32], [0, 256])
    right_hist = cv2.calcHist([right_gray.astype(np.uint8)], [0], None, [32], [0, 256])
    cv2.normalize(left_hist, left_hist)
    cv2.normalize(right_hist, right_hist)
    change_bboxes = {
        _threshold_key(threshold): bbox
        for threshold in (1.0, 5.0, 10.0, 20.0, 40.0, 80.0, 160.0)
        if (
            (
                bbox := _change_bbox(
                    diff,
                    threshold=threshold,
                    offset_x=offset_x,
                    offset_y=offset_y,
                )
            )
            is not None
        )
    }
    return {
        "mean_absdiff": float(np.mean(diff)),
        "max_absdiff": float(np.max(diff)),
        "histogram_correlation": float(cv2.compareHist(left_hist, right_hist, cv2.HISTCMP_CORREL)),
        "change_bboxes": change_bboxes,
    }


def _temporal_source_refs(inputs: UavInputBundle) -> tuple[str, ...]:
    refs = inputs.source_refs()
    timestamped: list[tuple[float, int, str]] = []
    for index, source_ref in enumerate(refs):
        frame = inputs.get(source_ref)
        timestamp = getattr(frame, "timestamp_ms", None)
        if timestamp is None:
            return refs
        try:
            timestamp_number = float(timestamp)
        except (TypeError, ValueError):
            return refs
        if not np.isfinite(timestamp_number):
            return refs
        timestamped.append((timestamp_number, index, source_ref))
    timestamped.sort()
    return tuple(source_ref for _timestamp, _index, source_ref in timestamped)


def _change_bbox(
    diff: np.ndarray,
    *,
    threshold: float,
    offset_x: int = 0,
    offset_y: int = 0,
) -> dict[str, int] | None:
    mask = np.asarray(diff >= float(threshold), dtype=np.uint8)
    points = cv2.findNonZero(mask)
    if points is None:
        return None
    x, y, width, height = cv2.boundingRect(points)
    return {
        "x": int(x + offset_x),
        "y": int(y + offset_y),
        "width": int(width),
        "height": int(height),
    }


def _metric_roi(
    roi: Mapping[str, Any] | None,
    *,
    shape: tuple[int, ...],
) -> tuple[int, int, int, int] | None:
    if not roi:
        return None
    try:
        x = int(roi.get("x", 0))
        y = int(roi.get("y", 0))
        width = int(roi.get("width", 0))
        height = int(roi.get("height", 0))
    except (TypeError, ValueError):
        return None
    image_height, image_width = shape[:2]
    if (
        x < 0
        or y < 0
        or width <= 0
        or height <= 0
        or x + width > image_width
        or y + height > image_height
    ):
        return None
    return x, y, width, height


def _threshold_key(value: float) -> str:
    return f"{float(value):g}"


def _gray_float(image: np.ndarray) -> np.ndarray:
    if image.ndim == 2:
        gray = image
    else:
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    return gray.astype(np.float32, copy=False)


def _timestamp_delta_ms(left: Any, right: Any) -> float | None:
    left_value = getattr(left, "timestamp_ms", None)
    right_value = getattr(right, "timestamp_ms", None)
    if left_value is None or right_value is None:
        return None
    return float(right_value) - float(left_value)


def _safe_name(value: str) -> str:
    cleaned = "".join(char if char.isalnum() or char in {"-", "_"} else "_" for char in value)
    return cleaned.strip("_") or "plan"
