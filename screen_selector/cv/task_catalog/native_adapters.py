"""Kind-aware dispatch to existing native CV authoring/compile paths."""

from __future__ import annotations
from typing import Any, Mapping

from .contracts import RecipeDefinition, RecipeKind, TaskDefinition
from .lowering import (
    compile_catalog_pipeline,
    lower_linear_pipeline_recipe,
)
from .method_graph_adapter import (
    compile_catalog_method_graph,
    lower_method_graph_recipe,
)


def create_native_draft(
    task: TaskDefinition,
    recipe: RecipeDefinition,
    *,
    cv_mode: str | None = None,
    parameter_values: Mapping[str, Any] | None = None,
):
    if recipe.kind is RecipeKind.LINEAR_PIPELINE:
        return lower_linear_pipeline_recipe(
            task,
            recipe,
            cv_mode=cv_mode,
            parameter_values=parameter_values,
        )
    if recipe.kind is RecipeKind.METHOD_GRAPH:
        return lower_method_graph_recipe(
            task,
            recipe,
            cv_mode=cv_mode,
            parameter_values=parameter_values,
        )
    raise NotImplementedError(
        f"Draft lowering is not implemented for {recipe.kind.value!r}."
    )


def compile_native_recipe(
    task: TaskDefinition,
    recipe: RecipeDefinition,
    *,
    cv_mode: str | None = None,
    parameter_values: Mapping[str, Any] | None = None,
):
    if recipe.kind is RecipeKind.LINEAR_PIPELINE:
        return compile_catalog_pipeline(
            task,
            recipe,
            cv_mode=cv_mode,
            parameter_values=parameter_values,
        )
    if recipe.kind is RecipeKind.METHOD_GRAPH:
        return compile_catalog_method_graph(
            task,
            recipe,
            cv_mode=cv_mode,
            parameter_values=parameter_values,
        )
    raise NotImplementedError(
        f"Compilation is not implemented for {recipe.kind.value!r}."
    )


__all__ = ["compile_native_recipe", "create_native_draft"]
