from __future__ import annotations

import copy
from typing import Any, Dict

from screen_selector.selector.domain.result_models import ConfigSnapshot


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

    metadata: Dict[str, Any] = {}
    if normalized_mode == "Pipeline":
        linear_pipeline_spec = _copy_dict(config.get("linear_pipeline"))
        advanced_method_flow_spec = _copy_dict(config.get("advanced_method_flow"))
        advanced_linear_export = _copy_dict(config.get("advanced_linear_export"))
        if config.get("advanced_runtime_selected") is not None:
            metadata["advanced_runtime_selected"] = bool(
                config.get("advanced_runtime_selected")
            )
        if advanced_linear_export:
            metadata["advanced_linear_export"] = advanced_linear_export
        issues = config.get("advanced_linear_export_issues")
        if isinstance(issues, list) and issues:
            metadata["advanced_linear_export_issues"] = list(issues)
        warnings = config.get("advanced_linear_export_warnings")
        if isinstance(warnings, list) and warnings:
            metadata["advanced_linear_export_warnings"] = list(warnings)

        run_kind = "advanced_method_flow" if advanced_method_flow_spec else "linear_pipeline"
        canonical_params = (
            linear_pipeline_spec or advanced_linear_export or _copy_dict(config)
        )
        return ConfigSnapshot(
            schema_version=1,
            run_kind=run_kind,
            method_key="Pipeline",
            runtime=runtime,
            linear_pipeline_spec=linear_pipeline_spec,
            advanced_method_flow_spec=advanced_method_flow_spec,
            canonical_params=canonical_params,
            ui_params=_copy_dict(config),
            metadata=metadata,
        )

    return ConfigSnapshot(
        schema_version=1,
        run_kind="single_method",
        method_key=normalized_mode,
        runtime=runtime,
        single_method_params=_copy_dict(config),
        canonical_params=_copy_dict(config),
        ui_params=_copy_dict(config),
        metadata=metadata,
    )
