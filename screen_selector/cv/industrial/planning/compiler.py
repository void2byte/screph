from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
import json
from typing import Any

from ...pipeline.models import PipelineSpec, serialize_pipeline_spec
from ..domain.actions import IndustrialAction, IndustrialActionStep
from ..domain.coordinates import IMAGE_PX, SpatialContract
from ..domain.plans import IndustrialCvPlan


class IndustrialActionCompileError(ValueError):
    def __init__(
        self,
        message: str,
        *,
        code: str = "invalid_action_contract",
        step_id: str = "",
    ):
        self.code = str(code or "invalid_action_contract")
        self.step_id = str(step_id or "")
        super().__init__(str(message or "Industrial action compilation failed."))


INDUSTRIAL_PIPELINE_SPEC_HASH_SCHEMA = "industrial-pipeline-spec-hash.v1"
_INDUSTRIAL_PIPELINE_V1_PIPELINE_SCHEMA_VERSION = "0.1.0"
_DERIVED_PIPELINE_HASH_METADATA_KEYS = {
    "pipeline_spec_hash_schema",
    "pipeline_spec_hashes",
}


@dataclass(frozen=True)
class CompiledIndustrialAction:
    action: IndustrialAction
    spatial: SpatialContract
    pipeline_spec: PipelineSpec
    bindings: tuple[dict[str, Any], ...] = ()


def compile_industrial_action(
    plan: IndustrialCvPlan,
    action: IndustrialAction,
) -> CompiledIndustrialAction:
    bound_action, spatial, bindings = bind_industrial_action(plan, action)
    return CompiledIndustrialAction(
        action=bound_action,
        spatial=spatial,
        pipeline_spec=plan.to_pipeline_spec(bound_action, spatial=spatial),
        bindings=bindings,
    )


def industrial_pipeline_spec_hash(spec: PipelineSpec) -> str:
    """Hash the historical v1 compiled-pipeline canonical projection."""
    payload = serialize_pipeline_spec(spec)
    # v1 predates the PipelineSpec authoring-identity schema. Preserve that
    # exact projection so persisted Industrial evidence remains verifiable.
    payload.pop("spec_id", None)
    payload.pop("spec_kind", None)
    payload.pop("revision", None)
    payload["schema_version_semver"] = (
        _INDUSTRIAL_PIPELINE_V1_PIPELINE_SCHEMA_VERSION
    )
    metadata = dict(payload.get("metadata") or {})
    for key in _DERIVED_PIPELINE_HASH_METADATA_KEYS:
        metadata.pop(key, None)
    payload["metadata"] = metadata
    encoded = json.dumps(
        payload,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


def bind_industrial_action(
    plan: IndustrialCvPlan,
    action: IndustrialAction,
) -> tuple[IndustrialAction, SpatialContract, tuple[dict[str, Any], ...]]:
    spatial = _effective_spatial(plan.spatial, action)
    bindings: list[dict[str, Any]] = []
    steps: list[IndustrialActionStep] = []
    for step in action.steps:
        if str(step.step_type or "").strip() != "roi_extract":
            steps.append(step)
            continue
        bound_step, binding = _bind_roi_extract(action, step)
        steps.append(bound_step)
        if binding:
            bindings.append(binding)
    if action.roi and not bindings:
        raise IndustrialActionCompileError(
            "Industrial action.roi requires roi_extract source='action.roi'."
        )
    if len(bindings) > 1:
        raise IndustrialActionCompileError(
            "Industrial action.roi may be bound by only one roi_extract step."
        )
    return replace(action, steps=tuple(steps)), spatial, tuple(bindings)


def _effective_spatial(
    plan_spatial: SpatialContract,
    action: IndustrialAction,
) -> SpatialContract:
    params_spatial = action.params.get("spatial")
    roi_spatial = action.roi.get("spatial")
    if params_spatial and roi_spatial:
        raise IndustrialActionCompileError(
            "Industrial action declares spatial overrides in both params and roi."
        )
    raw_override = params_spatial or roi_spatial
    if raw_override is None:
        return plan_spatial
    if not isinstance(raw_override, dict):
        raise IndustrialActionCompileError(
            "Industrial action spatial override must be an object."
        )
    try:
        return plan_spatial.with_overrides(raw_override)
    except (TypeError, ValueError) as exc:
        raise IndustrialActionCompileError(
            f"Industrial action spatial override is invalid: {exc}"
        ) from exc


def _bind_roi_extract(
    action: IndustrialAction,
    step: IndustrialActionStep,
) -> tuple[IndustrialActionStep, dict[str, Any] | None]:
    params = dict(step.params or {})
    source = str(params.pop("source", "") or "").strip()
    if not source:
        if action.roi:
            raise IndustrialActionCompileError(
                "roi_extract must declare source='action.roi' when action.roi exists.",
                step_id=step.id,
            )
        return step, None
    if source != "action.roi":
        raise IndustrialActionCompileError(
            f"Unsupported roi_extract source binding: {source!r}.",
            code="unsupported_source_adapter",
            step_id=step.id,
        )
    if any(key in params for key in ("x", "y", "width", "height", "w", "h")):
        raise IndustrialActionCompileError(
            "roi_extract cannot combine source='action.roi' with explicit geometry.",
            step_id=step.id,
        )
    roi = dict(action.roi or {})
    if not roi:
        raise IndustrialActionCompileError(
            "roi_extract source='action.roi' requires action.roi.",
            step_id=step.id,
        )
    space = str(roi.get("space") or "").strip()
    if space != IMAGE_PX:
        raise IndustrialActionCompileError(
            "action.roi space must be 'image_px' for roi_extract binding.",
            code="invalid_spatial_contract",
            step_id=step.id,
        )
    geometry = {
        "x": _required_int(roi, "x", step.id),
        "y": _required_int(roi, "y", step.id),
        "width": _required_int(roi, "width", step.id, alias="w"),
        "height": _required_int(roi, "height", step.id, alias="h"),
    }
    if geometry["width"] <= 0 or geometry["height"] <= 0:
        raise IndustrialActionCompileError(
            "action.roi width and height must be positive.",
            step_id=step.id,
        )
    if geometry["x"] < 0 or geometry["y"] < 0:
        raise IndustrialActionCompileError(
            "action.roi x and y must be non-negative.",
            step_id=step.id,
        )
    return (
        replace(step, params={**params, **geometry}),
        {
            "step_id": step.id,
            "source": "action.roi",
            "space": space,
            "geometry": geometry,
        },
    )


def _required_int(
    payload: dict[str, Any],
    key: str,
    step_id: str,
    *,
    alias: str = "",
) -> int:
    raw = payload.get(key)
    if raw is None and alias:
        raw = payload.get(alias)
    if raw is None:
        raise IndustrialActionCompileError(
            f"action.roi {key} is required.",
            step_id=step_id,
        )
    try:
        numeric = int(raw)
    except (TypeError, ValueError) as exc:
        raise IndustrialActionCompileError(
            f"action.roi {key} must be an integer.",
            step_id=step_id,
        ) from exc
    if isinstance(raw, float) and not raw.is_integer():
        raise IndustrialActionCompileError(
            f"action.roi {key} must be an integer.",
            step_id=step_id,
        )
    return numeric
