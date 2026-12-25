"""Materialize shared controls into native specs; never execute a second engine."""

from __future__ import annotations

from typing import Any, Mapping

from screen_selector.cv.pipeline.registry import (
    get_step_definitions,
    normalize_step_params,
)

from .parameters import parameter_values


def apply_recipe_parameters(spec, recipe, values: Mapping[str, Any] | None) -> dict:
    effective = parameter_values(recipe.parameters, values)
    if not recipe.parameters:
        return effective
    steps = getattr(spec, "steps", None)
    if steps is None:
        steps = spec.nodes
    by_id = {step.id: step for step in steps}
    definitions = get_step_definitions(cv_mode=spec.cv_mode)
    pending: dict[str, dict] = {}
    for control in recipe.parameters:
        for binding in control.bindings:
            step = by_id.get(binding.step_id)
            if step is None or not step.enabled:
                raise ValueError(
                    f"Recipe control references absent/disabled step {binding.step_id!r}."
                )
            step_type = getattr(step, "type", None) or step.node_type
            definition = definitions.get(step_type)
            if definition is None or binding.parameter not in {
                item.name for item in definition.params
            }:
                raise ValueError(
                    f"Unknown recipe target {binding.step_id}.{binding.parameter}."
                )
            params = pending.setdefault(step.id, dict(step.params))
            params[binding.parameter] = effective[control.key]
    # Validate the whole fan-out before mutating any step. Normalizers may clamp
    # or coerce ordinary editor input; a public recipe control must not hide that.
    for step_id, params in pending.items():
        step = by_id[step_id]
        step_type = getattr(step, "type", None) or step.node_type
        normalized = normalize_step_params(step_type, params, cv_mode=spec.cv_mode)
        for control in recipe.parameters:
            for binding in control.bindings:
                if binding.step_id == step_id:
                    actual, expected = (
                        normalized.get(binding.parameter),
                        effective[control.key],
                    )
                    if type(actual) is not type(expected) or actual != expected:
                        raise ValueError(
                            f"Recipe value is outside operation contract: {step_id}.{binding.parameter}."
                        )
        pending[step_id] = normalized
    for step_id, params in pending.items():
        by_id[step_id].params = params
    return effective
