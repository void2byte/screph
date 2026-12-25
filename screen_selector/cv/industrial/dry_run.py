from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from typing import Any, Mapping

from .domain.inputs import IndustrialInputBundle
from .domain.markup import map_industrial_run_to_markup_refs
from .domain.plans import IndustrialCvPlan
from .execution.runner import IndustrialCvPlanRunner, IndustrialCvPlanRunnerConfig
from .planning.validator import IndustrialPlanValidationError


INDUSTRIAL_PLAN_DRY_RUN_SCHEMA = "industrial-plan-dry-run.v1"


@dataclass(frozen=True)
class IndustrialPlanDryRunResult:
    payload: dict[str, Any]

    @property
    def can_apply_plan(self) -> bool:
        return bool(self.payload.get("can_apply_plan"))

    def to_dict(self) -> dict[str, Any]:
        return dict(self.payload)


def resolve_industrial_input_bundle(host: object) -> IndustrialInputBundle:
    inputs = getattr(host, "industrial_cv_input_bundle", None)
    if inputs is None:
        inputs = getattr(host, "industrial_input_bundle", None)
    if inputs is not None:
        if not isinstance(inputs, IndustrialInputBundle):
            raise TypeError("Industrial inputs must be an IndustrialInputBundle.")
        return inputs

    frames = getattr(host, "industrial_cv_input_frames", None)
    if frames is None:
        frames = getattr(host, "industrial_input_frames", None)
    if frames is not None:
        if not isinstance(frames, Mapping):
            raise TypeError("Industrial input frames must be a source_ref mapping.")
        metadata = getattr(host, "industrial_cv_input_metadata", None)
        if metadata is None:
            metadata = getattr(host, "industrial_input_metadata", None)
        if metadata is not None and not isinstance(metadata, Mapping):
            raise TypeError("Industrial input metadata must be an object.")
        return IndustrialInputBundle.from_frames(
            frames,
            metadata=dict(metadata or {}),
        )

    raise ValueError(
        "Industrial inputs are missing. Set industrial_cv_input_bundle "
        "or industrial_cv_input_frames before previewing or running the plan."
    )


def run_industrial_plan_dry_run(
    plan: IndustrialCvPlan,
    inputs: IndustrialInputBundle,
    *,
    task_card: Mapping[str, Any] | None = None,
    preset: Mapping[str, Any] | None = None,
) -> IndustrialPlanDryRunResult:
    """Execute an Industrial plan without persistence or terminal side effects."""
    if not isinstance(plan, IndustrialCvPlan):
        raise TypeError("Industrial dry-run requires an IndustrialCvPlan.")
    if not isinstance(inputs, IndustrialInputBundle):
        raise TypeError("Industrial dry-run requires an IndustrialInputBundle.")

    run_id = _dry_run_id(plan, inputs)
    try:
        result = IndustrialCvPlanRunner(
            IndustrialCvPlanRunnerConfig(allow_side_effect_steps=False)
        ).run_plan(plan, inputs, run_id=run_id)
    except IndustrialPlanValidationError as exc:
        diagnostics = [item.to_dict() for item in exc.diagnostics]
        return IndustrialPlanDryRunResult(
            _payload(
                plan=plan,
                inputs=inputs,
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
        item.to_dict()
        for item in map_industrial_run_to_markup_refs(run).refs
    ]
    diagnostics = [item.to_dict() for item in run.diagnostics]
    state = "blocked" if run.status == "failed" else "ready"
    return IndustrialPlanDryRunResult(
        _payload(
            plan=plan,
            inputs=inputs,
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
    plan: IndustrialCvPlan,
    inputs: IndustrialInputBundle,
    run_id: str,
    run_status: str,
    diagnostics: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    state: str,
    task_card: Mapping[str, Any] | None,
    preset: Mapping[str, Any] | None,
) -> dict[str, Any]:
    return {
        "schema_version": INDUSTRIAL_PLAN_DRY_RUN_SCHEMA,
        "state": state,
        "can_apply_plan": state == "ready",
        "cv_mode": "industrial",
        "plan_id": plan.plan_id,
        "plan": plan.to_dict(),
        "run_id": run_id,
        "run_status": run_status,
        "task_id": str(dict(task_card or {}).get("task_id") or ""),
        "preset_id": str(dict(preset or {}).get("preset_id") or ""),
        "source_refs": [frame.source_ref for frame in inputs.frames],
        "candidate_count": len(candidates),
        "candidates": candidates,
        "diagnostic_count": len(diagnostics),
        "diagnostics": diagnostics,
        "effects": {
            "side_effect_steps_allowed": False,
            "run_persisted": False,
            "plan_applied": False,
            "canonical_markup_mutated": False,
        },
    }


def _dry_run_id(
    plan: IndustrialCvPlan,
    inputs: IndustrialInputBundle,
) -> str:
    identity = {
        "plan": plan.to_dict(),
        "inputs": [frame.provenance() for frame in inputs.frames],
    }
    encoded = json.dumps(
        identity,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return f"dry_run_{hashlib.sha256(encoded).hexdigest()[:20]}"
