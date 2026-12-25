"""Lower catalog recipes into current native CV authoring specs."""

from __future__ import annotations

import hashlib
from typing import Any, Mapping

from screen_selector.cv.app_mode import parse_app_mode
from screen_selector.cv.pipeline.builtin_specs import (
    BUILTIN_PIPELINE_REGISTRY_ID,
    build_builtin_pipeline_spec,
    builtin_pipeline_native_ref,
)
from screen_selector.cv.pipeline.compiler import compile_pipeline_spec
from screen_selector.cv.pipeline.models import (
    PipelineSpec,
    StepSpec,
    canonicalize_pipeline_spec,
    pipeline_spec_semantic_digest,
)
from screen_selector.cv.pipeline.spec_identity import (
    CVCatalogBindingState,
    build_catalog_binding_identity,
)

from .contracts import RecipeDefinition, RecipeKind, TaskDefinition
from .provenance import attach_catalog_provenance
from .parameter_binding import apply_recipe_parameters


def lower_linear_pipeline_recipe(
    task: TaskDefinition,
    recipe: RecipeDefinition,
    *,
    cv_mode: str | None = None,
    parameter_values: Mapping[str, Any] | None = None,
) -> PipelineSpec:
    if recipe.kind is not RecipeKind.LINEAR_PIPELINE:
        raise ValueError(
            f"Recipe {recipe.recipe_id!r} is not a linear pipeline."
        )
    requested_mode = parse_app_mode(cv_mode or recipe.cv_modes[0]).value
    if requested_mode not in task.cv_modes or requested_mode not in recipe.cv_modes:
        raise ValueError(
            f"CV mode {requested_mode!r} is not shared by task and recipe."
        )
    binding_identity = catalog_binding_identity(task, recipe)
    native_ref = dict(recipe.native_ref or {})
    if native_ref.get("registry_id") == BUILTIN_PIPELINE_REGISTRY_ID:
        spec = _resolve_builtin_pipeline(recipe, requested_mode)
    else:
        spec_id = (
            "catalog-pipeline-"
            + hashlib.sha256(
                binding_identity.encode("utf-8")
            ).hexdigest()[:24]
        )
        spec = canonicalize_pipeline_spec(
            PipelineSpec(
                cv_mode=parse_app_mode(requested_mode),
                spec_id=spec_id,
                steps=[
                    StepSpec(
                        id=step.step_id,
                        type=step.step_type,
                        enabled=step.enabled,
                        params=dict(step.params),
                    )
                    for step in recipe.steps
                ],
            )
        )

    effective_parameters = apply_recipe_parameters(spec, recipe, parameter_values)
    semantic_digest = pipeline_spec_semantic_digest(spec)
    return attach_catalog_provenance(
        spec,
        task=task,
        recipe=recipe,
        spec_semantic_digest=semantic_digest,
        native_ref=native_ref,
        parameter_values=effective_parameters,
    )


def catalog_binding_identity(
    task: TaskDefinition,
    recipe: RecipeDefinition,
) -> str:
    return build_catalog_binding_identity(
        task_id=task.task_id,
        task_version=task.task_version,
        recipe_id=recipe.recipe_id,
        recipe_version=recipe.recipe_version,
        recipe_digest=recipe.digest,
    )


def compile_catalog_pipeline(
    task: TaskDefinition,
    recipe: RecipeDefinition,
    *,
    cv_mode: str | None = None,
    parameter_values: Mapping[str, Any] | None = None,
):
    """Compile through the existing engine while preserving catalog identity."""

    spec = lower_linear_pipeline_recipe(task, recipe, cv_mode=cv_mode, parameter_values=parameter_values)
    compiled = compile_pipeline_spec(spec)
    expected_identity = catalog_binding_identity(task, recipe)
    if (
        compiled.catalog_binding.state
        is not CVCatalogBindingState.RESOLVED
        or compiled.catalog_binding.identity != expected_identity
    ):
        raise ValueError(
            "Catalog pipeline identity was not preserved by the compiler."
        )
    return compiled


def _resolve_builtin_pipeline(
    recipe: RecipeDefinition,
    requested_mode: str,
) -> PipelineSpec:
    native_ref = dict(recipe.native_ref or {})
    preset_id = str(native_ref.get("preset_id") or "").strip()
    try:
        expected_ref = builtin_pipeline_native_ref(preset_id)
        spec = build_builtin_pipeline_spec(preset_id)
    except KeyError as exc:
        raise ValueError(
            f"Recipe {recipe.recipe_id!r} references an unknown built-in "
            f"pipeline {preset_id!r}."
        ) from exc
    if native_ref != expected_ref:
        raise ValueError(
            f"Recipe {recipe.recipe_id!r} has a stale built-in pipeline "
            "reference."
        )
    expected_steps = tuple(
        {
            "step_id": step.id,
            "step_type": step.type,
            "enabled": bool(step.enabled),
            "params": dict(step.params),
        }
        for step in spec.steps
    )
    recipe_steps = tuple(step.to_dict() for step in recipe.steps)
    if recipe_steps != expected_steps:
        raise ValueError(
            f"Recipe {recipe.recipe_id!r} overrides its referenced built-in "
            "pipeline."
        )
    # Resolve and verify the immutable template first, then create a new
    # subject-specific draft. The compiler checks its actual method catalog.
    spec.cv_mode = parse_app_mode(requested_mode)
    return spec
