from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from typing import Any, Mapping

from .domain.markup import map_uav_run_to_markup_refs
from .domain.plans import UavCvPlan
from .domain.sources import UavInputBundle
from .execution.runner import UavCvPlanRunner, UavCvPlanRunnerConfig
from .planning.validator import UavPlanValidationError


UAV_PLAN_DRY_RUN_SCHEMA = "uav-plan-dry-run.v1"


@dataclass(frozen=True)
class UavPlanDryRunResult:
    payload: dict[str, Any]

    @property
    def can_apply_plan(self) -> bool:
        return bool(self.payload.get("can_apply_plan"))

    def to_dict(self) -> dict[str, Any]:
        return dict(self.payload)


def resolve_uav_input_bundle(host: object) -> UavInputBundle:
    inputs = getattr(host, "uav_cv_input_bundle", None)
    if inputs is None:
        inputs = getattr(host, "uav_input_bundle", None)
    if not isinstance(inputs, UavInputBundle):
        raise ValueError(
            "UAV inputs are missing. Set uav_cv_input_bundle before "
            "previewing a UAV preset draft."
        )
    return inputs


def run_uav_plan_dry_run(
    plan: UavCvPlan,
    inputs: UavInputBundle,
    *,
    task_card: Mapping[str, Any] | None = None,
    preset: Mapping[str, Any] | None = None,
) -> UavPlanDryRunResult:
    if not isinstance(plan, UavCvPlan):
        raise TypeError("UAV dry-run requires a UavCvPlan.")
    if not isinstance(inputs, UavInputBundle):
        raise TypeError("UAV dry-run requires a UavInputBundle.")
    run_id = _dry_run_id(plan, inputs)
    try:
        result = UavCvPlanRunner(
            UavCvPlanRunnerConfig(allow_side_effect_steps=False)
        ).run_plan(plan, inputs, run_id=run_id)
    except UavPlanValidationError as exc:
        diagnostics = [item.to_dict() for item in exc.diagnostics]
        return UavPlanDryRunResult(
            _payload(
                plan=plan,
                run_id=run_id,
                run_status="validation_failed",
                diagnostics=diagnostics,
                candidates=[],
                state="blocked",
                task_card=task_card,
                preset=preset,
            )
        )
    run = result.run
    candidates = [
        item.to_dict() for item in map_uav_run_to_markup_refs(run).refs
    ]
    diagnostics = [item.to_dict() for item in run.diagnostics]
    state = "blocked" if run.status == "failed" else "ready"
    return UavPlanDryRunResult(
        _payload(
            plan=plan,
            run_id=run.run_id,
            run_status=run.status,
            diagnostics=diagnostics,
            candidates=candidates,
            state=state,
            task_card=task_card,
            preset=preset,
        )
    )


def _payload(
    *,
    plan: UavCvPlan,
    run_id: str,
    run_status: str,
    diagnostics: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    state: str,
    task_card: Mapping[str, Any] | None,
    preset: Mapping[str, Any] | None,
) -> dict[str, Any]:
    task = dict(task_card or {})
    preset_payload = dict(preset or {})
    return {
        "schema_version": UAV_PLAN_DRY_RUN_SCHEMA,
        "state": state,
        "can_apply_plan": state == "ready",
        "cv_mode": "uav",
        "plan_id": plan.plan_id,
        "plan": plan.to_dict(),
        "run_id": run_id,
        "run_status": run_status,
        "task_id": str(task.get("task_id") or ""),
        "preset_id": str(preset_payload.get("preset_id") or ""),
        "candidate_count": len(candidates),
        "candidates": candidates,
        "diagnostic_count": len(diagnostics),
        "diagnostics": diagnostics,
        "temporal_preview": _temporal_preview(plan, candidates, dry_run_state=state),
        "effects": {
            "side_effect_steps_allowed": False,
            "run_persisted": False,
            "plan_applied": False,
            "canonical_markup_mutated": False,
            "flight_control_invoked": False,
        },
    }


def _temporal_preview(
    plan: UavCvPlan,
    candidates: list[dict[str, Any]],
    *,
    dry_run_state: str,
) -> dict[str, Any]:
    pair = dict(plan.metadata.get("temporal_frame_pair", {}) or {})
    if pair:
        change_candidates = [
            item
            for item in candidates
            if str(item.get("type_id") or "") == "CHANGE_REGION"
        ]
        if dry_run_state == "blocked":
            # The frames were not compared, so "no change" would be a false result.
            pair_state = "blocked"
        else:
            pair_state = "change_detected" if change_candidates else "no_change_detected"
        return {
            "available": True,
            "kind": "frame_pair",
            "state": pair_state,
            "reference_frame_ref": str(pair.get("reference_frame_ref") or ""),
            "current_frame_ref": str(pair.get("current_frame_ref") or ""),
            "reference_timestamp_ms": pair.get("reference_timestamp_ms"),
            "current_timestamp_ms": pair.get("current_timestamp_ms"),
            "delta_ms": pair.get("delta_ms"),
            "change_candidate_count": len(change_candidates),
            "change_candidate_geometry": (
                dict(change_candidates[0].get("geometry", {}) or {})
                if change_candidates
                else {}
            ),
        }
    return {"available": False, "state": "not_applicable"}


def _dry_run_id(plan: UavCvPlan, inputs: UavInputBundle) -> str:
    encoded = json.dumps(
        {
            "plan": plan.to_dict(),
            "inputs": [
                {
                    "source_ref": source_ref,
                    "content_hash": frame.content_hash,
                    "timestamp_ms": frame.timestamp_ms,
                }
                for source_ref, frame in inputs.frames.items()
            ],
        },
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return f"dry_run_{hashlib.sha256(encoded).hexdigest()[:20]}"
