"""Canonical immutable recipe and codegen IR for temporal CV lifecycle execution."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Mapping


TEMPORAL_EXECUTION_RECIPE_SCHEMA = "screph.temporal_execution_recipe.v1"
TEMPORAL_CODEGEN_IR_SCHEMA = "screph.temporal_codegen_ir.v1"


def _plain_json(value: Any, *, path: str = "recipe") -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{path} contains a non-finite float")
        return float(value)
    if isinstance(value, Mapping):
        return {
            str(key): _plain_json(item, path=f"{path}.{key}")
            for key, item in value.items()
        }
    if isinstance(value, (tuple, list)):
        return [_plain_json(item, path=f"{path}[]") for item in value]
    raise TypeError(f"{path} contains non-JSON value {type(value).__name__}")


def _hash(payload: Mapping[str, Any]) -> str:
    canonical = dict(payload)
    canonical.pop("recipe_hash", None)
    encoded = json.dumps(
        canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def build_temporal_execution_recipe(
    run_spec,
    *,
    input_snapshot_hash: str,
    execution_provenance: Mapping[str, Any],
) -> dict[str, Any]:
    seed_bbox = dict(run_spec.params).get("seed_bbox")
    recipe = _plain_json(
        {
            "schema_version": TEMPORAL_EXECUTION_RECIPE_SCHEMA,
            "recipe_id": f"temporal:{run_spec.run_id}",
            "processor_id": run_spec.processor_id,
            "provider_params": dict(run_spec.params),
            "source": {
                "project_ref": (
                    run_spec.project_binding.project_ref
                    if run_spec.project_binding is not None
                    else ""
                ),
                "project_generation": (
                    run_spec.project_binding.project_generation
                    if run_spec.project_binding is not None
                    else None
                ),
                "input_snapshot_id": run_spec.input_snapshot.snapshot_id,
                "input_snapshot_hash": input_snapshot_hash,
                "timeline_id": run_spec.input_snapshot.timeline_id,
                "timeline_revision": run_spec.input_snapshot.timeline_revision,
                "frame_count": len(run_spec.input_snapshot.entries),
                "source_verification": dict(run_spec.source_verification),
                "source_catalog": dict(run_spec.source_catalog),
            },
            "execution": {
                "scope": run_spec.scope,
                "direction": run_spec.direction,
                "stride": run_spec.stride,
                "processing_scale": run_spec.processing_scale,
                "pre_roll_frames": run_spec.pre_roll_frames,
                "post_roll_frames": run_spec.post_roll_frames,
                "gap_policy": run_spec.gap_policy,
                "parameter_revision": run_spec.parameter_revision,
                "seed_policy": {
                    "kind": "explicit_bbox" if seed_bbox is not None else "none",
                    "seed_bbox": seed_bbox,
                },
                "definition": dict(run_spec.execution_definition),
                "authored_recipe_digest": (
                    run_spec.authored_recipe_digest
                ),
                "compiled_plan_digest": run_spec.compiled_plan_digest,
                "capability_plan": dict(run_spec.capability_plan),
                "budget": run_spec.budget.to_dict(),
            },
            "implementation_provenance": dict(execution_provenance),
            "lifecycle": [
                {"order": 0, "operation": "open", "input": "compiled_recipe"},
                {"order": 1, "operation": "process", "cardinality": "zero_or_more_frames"},
                {
                    "order": 2,
                    "operation": "reset",
                    "condition": f"gap_policy:{run_spec.gap_policy}",
                },
                {"order": 3, "operation": "flush", "condition": "completed"},
                {"order": 4, "operation": "close", "condition": "always"},
            ],
        }
    )
    recipe["recipe_hash"] = _hash(recipe)
    return recipe


def validate_temporal_execution_recipe(value: Mapping[str, Any]) -> dict[str, Any]:
    recipe = _plain_json(value)
    if recipe.get("schema_version") != TEMPORAL_EXECUTION_RECIPE_SCHEMA:
        raise ValueError("Unsupported temporal execution recipe schema")
    declared = str(recipe.get("recipe_hash") or "")
    if not declared or declared != _hash(recipe):
        raise ValueError("Temporal execution recipe hash mismatch")
    if not str(recipe.get("processor_id") or ""):
        raise ValueError("Temporal execution recipe has no processor_id")
    catalog = recipe.get("source", {}).get("source_catalog")
    if catalog:
        from screen_selector.capture.application.frozen_source_catalog import validate_source_catalog
        validate_source_catalog(catalog)
    operations = [str(item.get("operation") or "") for item in recipe.get("lifecycle") or ()]
    if operations != ["open", "process", "reset", "flush", "close"]:
        raise ValueError("Temporal lifecycle must be open/process/reset/flush/close")
    return recipe


def temporal_recipe_to_codegen_ir(value: Mapping[str, Any]) -> dict[str, Any]:
    recipe = validate_temporal_execution_recipe(value)
    execution = dict(recipe["execution"])
    return {
        "schema_version": TEMPORAL_CODEGEN_IR_SCHEMA,
        "recipe_hash": recipe["recipe_hash"],
        "processor_id": recipe["processor_id"],
        "provider_params": dict(recipe["provider_params"]),
        "source": dict(recipe["source"]),
        "execution": execution,
        "implementation_provenance": dict(recipe["implementation_provenance"]),
        "ordered_lifecycle": [dict(item) for item in recipe["lifecycle"]],
    }


__all__ = [
    "TEMPORAL_CODEGEN_IR_SCHEMA",
    "TEMPORAL_EXECUTION_RECIPE_SCHEMA",
    "build_temporal_execution_recipe",
    "temporal_recipe_to_codegen_ir",
    "validate_temporal_execution_recipe",
]
