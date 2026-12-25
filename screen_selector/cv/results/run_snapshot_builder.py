from __future__ import annotations

import copy
from typing import Any, Dict

from screen_selector.cv.result_store.contracts import ConfigSnapshot
from screen_selector.cv.result_store.recipe_persistence import (
    prepare_config_snapshot_for_persistence,
    terminal_recipe_node_id,
)
from screen_selector.cv.result_store.execution_recipe import CVExecutionRecipeGraph


def _copy_dict(value: Dict[str, Any] | None) -> Dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    return copy.deepcopy(value)


def build_config_snapshot(
    *,
    mode: str,
    applied_config: Dict[str, Any] | None,
    runtime_name: str = "",
) -> ConfigSnapshot:
    normalized_mode = str(mode or "").strip()
    runtime = str(runtime_name or "").strip()
    config = _copy_dict(applied_config)
    execution_recipe_graph = _copy_dict(config.pop("execution_recipe_graph", None))
    legacy_recipe_adapter = bool(config.pop("_legacy_recipe_adapter", False))

    recipe = None
    recipe_canonical_params: Dict[str, Any] = {}
    if execution_recipe_graph:
        recipe = CVExecutionRecipeGraph.from_dict(execution_recipe_graph)
        root_id = terminal_recipe_node_id(recipe)
        root = next(node for node in recipe.nodes if node.node_id == root_id)
        if len(root.steps) == 1:
            recipe_canonical_params = dict(root.steps[0].params)
        elif root.steps:
            recipe_canonical_params = {
                "steps": [
                    {
                        "id": step.step_id,
                        "type": step.method_key,
                        "params": dict(step.params),
                        "settings": dict(step.settings),
                        "resources": [item.to_dict() for item in step.resources],
                        "seed": step.seed,
                    }
                    for step in root.steps
                ]
            }

    metadata: Dict[str, Any] = {}
    if legacy_recipe_adapter:
        metadata["reproducibility_reason"] = (
            "versioned legacy panel adapter reconstructed parameters from UI state"
        )
    if normalized_mode == "Pipeline":
        linear_pipeline_spec = _copy_dict(config.get("linear_pipeline"))
        advanced_method_flow_spec = _copy_dict(config.get("advanced_method_flow"))
        advanced_linear_export = _copy_dict(config.get("advanced_linear_export"))
        advanced_linear_export_report = _copy_dict(
            config.get("advanced_linear_export_report")
        )
        if config.get("advanced_runtime_selected") is not None:
            metadata["advanced_runtime_selected"] = bool(
                config.get("advanced_runtime_selected")
            )
        if advanced_linear_export:
            metadata["advanced_linear_export"] = advanced_linear_export
        if advanced_linear_export_report:
            metadata["advanced_linear_export_report"] = (
                advanced_linear_export_report
            )
        issues = config.get("advanced_linear_export_issues")
        if isinstance(issues, list) and issues:
            metadata["advanced_linear_export_issues"] = list(issues)
        warnings = config.get("advanced_linear_export_warnings")
        if isinstance(warnings, list) and warnings:
            metadata["advanced_linear_export_warnings"] = list(warnings)

        run_kind = "advanced_method_flow" if advanced_method_flow_spec else "linear_pipeline"
        canonical_params = recipe_canonical_params or (
            linear_pipeline_spec or advanced_linear_export or _copy_dict(config)
        )
        snapshot = ConfigSnapshot(
            schema_version=2 if recipe is not None else 1,
            run_kind=run_kind,
            method_key="Pipeline",
            runtime=runtime,
            linear_pipeline_spec=linear_pipeline_spec,
            advanced_method_flow_spec=advanced_method_flow_spec,
            canonical_params=canonical_params,
            ui_params=_copy_dict(config),
            execution_recipe_graph=execution_recipe_graph,
            reproducibility_status=(
                "reconstructed_legacy"
                if legacy_recipe_adapter
                else "lineage_unknown"
            ),
            metadata=metadata,
        )
        return prepare_config_snapshot_for_persistence(
            snapshot,
            legacy_reason="pipeline result predates immutable execution recipes",
        )

    canonical_params = recipe_canonical_params or _copy_dict(config)
    snapshot = ConfigSnapshot(
        schema_version=2 if recipe is not None else 1,
        run_kind="single_method",
        method_key=normalized_mode,
        runtime=runtime,
        single_method_params=_copy_dict(canonical_params),
        canonical_params=_copy_dict(canonical_params),
        ui_params=_copy_dict(config),
        execution_recipe_graph=execution_recipe_graph,
        reproducibility_status=(
            "reconstructed_legacy" if legacy_recipe_adapter else "lineage_unknown"
        ),
        metadata=metadata,
    )
    return prepare_config_snapshot_for_persistence(
        snapshot,
        legacy_reason="single-method result predates immutable execution recipes",
    )
