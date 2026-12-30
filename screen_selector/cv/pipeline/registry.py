from __future__ import annotations

from typing import Any, Dict

from ..compat_policy import (
    GENERIC_PARAM_ALIASES,
    RANGE_PARAM_ALIASES,
    STEP_PARAM_ALIASES,
)
from ..methods.core.output_modes import DEFAULT_OUTPUT_MODES, normalize_output_modes
from ..methods.core.param_normalization import normalize_params_against_schema
from ..methods.core.schema import Choice, ParamDef, StepDefinition
from ..app_mode import AppMode


class PipelineStepDefinitionError(ValueError):
    """Raised when a pipeline step is not defined for the requested CV mode."""


def get_step_title(
    step_type: str,
    *,
    cv_mode: AppMode | str = AppMode.GENERAL,
) -> str:
    from ..methods.core.registry import get_method_by_step_type

    method = get_method_by_step_type(step_type, cv_mode=cv_mode)
    definition = method.get_step_definition() if method is not None else None
    return definition.title if definition is not None else str(step_type)


def get_default_pipeline_step_types(
    *,
    cv_mode: AppMode | str = AppMode.GENERAL,
) -> tuple[str, ...]:
    """Return the mode-pack default selected by the composition root."""

    from ..methods.core.registry import default_pipeline_step_types

    return default_pipeline_step_types(cv_mode=cv_mode)


def _expand_range_aliases(mapped: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(mapped or {})
    for source_key, (min_key, max_key) in RANGE_PARAM_ALIASES.items():
        value = out.get(source_key)
        if isinstance(value, (list, tuple)) and len(value) >= 2:
            out.setdefault(min_key, value[0])
            out.setdefault(max_key, value[1])
    return out


def _canonical_param_key(
    key: str,
    per_step: Dict[str, str],
) -> str:
    generic_key = GENERIC_PARAM_ALIASES.get(key, key)
    return per_step.get(generic_key, generic_key)


def _remap_legacy_param_names(step_type: str, params: Dict[str, Any]) -> Dict[str, Any]:
    mapped: Dict[str, Any] = {}
    per_step = STEP_PARAM_ALIASES.get(str(step_type or "").strip(), {})
    normalized_items = [
        (str(raw_key or "").strip(), value)
        for raw_key, value in dict(params or {}).items()
        if str(raw_key or "").strip()
    ]
    explicit_canonical_keys = {
        key
        for key, _value in normalized_items
        if _canonical_param_key(key, per_step) == key
    }
    for key, value in normalized_items:
        canonical_key = _canonical_param_key(key, per_step)
        if key != canonical_key and canonical_key in explicit_canonical_keys:
            continue
        mapped[canonical_key] = value
    return _expand_range_aliases(mapped)


def _normalize_output_mode_aliases(params: Dict[str, Any]) -> Dict[str, Any]:
    normalized = dict(params or {})
    raw_output_mode = normalized.get("output_mode")
    output_mode = normalize_output_modes(raw_output_mode, default=())
    if bool(normalized.get("simple_cut", False)) and "output_mode" not in normalized:
        normalized["output_mode"] = ["cutout"]
        return normalized
    if raw_output_mode is not None:
        normalized["output_mode"] = list(
            normalize_output_modes(raw_output_mode, default=DEFAULT_OUTPUT_MODES)
        )
    return normalized


def remap_step_param_aliases(step_type: str, params: Dict[str, Any]) -> Dict[str, Any]:
    return _normalize_output_mode_aliases(_remap_legacy_param_names(step_type, params))


def normalize_step_params(
    step_type: str,
    params: Dict[str, Any],
    *,
    cv_mode: AppMode | str = AppMode.GENERAL,
) -> Dict[str, Any]:
    from ..methods.core.registry import get_method_by_step_type

    method = get_method_by_step_type(step_type, cv_mode=cv_mode)
    # Lookup trims user input. Persisted step keys must still match exactly.
    definition = (
        method.get_step_definition()
        if method is not None and str(method.step_type).strip() == step_type
        else None
    )
    remapped = remap_step_param_aliases(step_type, params)
    if definition is None:
        mode = str(getattr(cv_mode, "value", cv_mode))
        raise PipelineStepDefinitionError(
            f"Step {step_type!r} is not registered for {mode!r} mode."
        )

    defaults = dict(getattr(definition, "default_params", {}) or {})
    allowed_names = {
        str(getattr(param, "name", "") or "").strip()
        for param in tuple(getattr(definition, "params", ()) or ())
        if str(getattr(param, "name", "") or "").strip()
    }
    if not allowed_names:
        defaults.update(remapped)
        return defaults

    normalized = dict(defaults)
    for key, value in remapped.items():
        if key in allowed_names:
            normalized[key] = value
    return normalize_params_against_schema(
        tuple(getattr(definition, "params", ()) or ()),
        normalized,
    )


def merge_params_with_defaults(
    step_type: str,
    params: Dict[str, Any],
    *,
    cv_mode: AppMode | str = AppMode.GENERAL,
) -> Dict[str, Any]:
    return normalize_step_params(step_type, params, cv_mode=cv_mode)


def get_step_definitions_from_registry(
    *,
    cv_mode: AppMode | str = AppMode.GENERAL,
) -> Dict[str, StepDefinition]:
    """Build step definitions directly from the methods registry."""
    from ..methods.core.registry import get_all_methods

    resolved: Dict[str, StepDefinition] = {}
    for method in get_all_methods(cv_mode=cv_mode):
        step_type = str(getattr(method, "step_type", "") or "").strip()
        if not step_type:
            continue
        definition = method.get_step_definition()
        if definition is not None:
            resolved[step_type] = definition
    return resolved


def get_step_definitions(
    *,
    cv_mode: AppMode | str = AppMode.GENERAL,
) -> Dict[str, StepDefinition]:
    """Public step definitions API backed by the methods registry."""
    return get_step_definitions_from_registry(cv_mode=cv_mode)


def get_step_descriptors_from_registry(
    *,
    cv_mode: AppMode | str = AppMode.GENERAL,
) -> Dict[str, Any]:
    output: Dict[str, Any] = {}
    from ..methods.core.registry import get_pipeline_methods

    for method in get_pipeline_methods(cv_mode=cv_mode):
        step_type = str(getattr(method, "step_type", "") or "").strip()
        if not step_type:
            continue
        output[step_type] = method.get_descriptor()
    return output
