"""Task Catalog adapter for the existing method-flow snippet registry."""

from __future__ import annotations

from copy import deepcopy
import re
from typing import Any, Mapping

from screen_selector.cv.app_mode import parse_app_mode
from screen_selector.cv.pipeline.method_graph_ui.catalog import (
    reconcile_graph_node_contracts,
)
from screen_selector.cv.pipeline.method_graph_ui.comment_frames import (
    serialize_comment_frame,
)
from screen_selector.cv.pipeline.method_graph_ui.compiler import (
    compile_graph_spec,
)
from screen_selector.cv.pipeline.method_graph_ui.models import (
    GraphOutputBinding,
    GraphSpec,
    graph_spec_semantic_digest,
)
from screen_selector.cv.pipeline.method_graph_ui.snippets import (
    build_method_flow_snippet_package,
    get_method_flow_snippet,
)
from screen_selector.cv.pipeline.spec_identity import (
    CVCatalogBindingState,
    build_catalog_binding_identity,
)

from .contracts import RecipeDefinition, RecipeKind, TaskDefinition
from .provenance import attach_catalog_provenance
from .parameter_binding import apply_recipe_parameters


METHOD_GRAPH_SNIPPET_REGISTRY_ID = "screph.cv.method_flow.snippets"
METHOD_GRAPH_SNIPPET_SPEC_VERSION = "1.0.0"


def build_builtin_method_graph_spec(snippet_id: str) -> GraphSpec:
    normalized_id = str(snippet_id or "").strip()
    snippet = get_method_flow_snippet(normalized_id)
    package = build_method_flow_snippet_package(normalized_id)
    if snippet is None or package is None:
        raise KeyError(f"Unknown method-flow snippet: {normalized_id!r}.")

    nodes = deepcopy(list(package.nodes or ()))
    edges = deepcopy(list(package.edges or ()))
    node_id_map: dict[str, str] = {}
    type_counts: dict[str, int] = {}
    for index, node in enumerate(nodes, start=1):
        node_type = str(node.node_type or "node").strip()
        type_counts[node_type] = type_counts.get(node_type, 0) + 1
        stable_id = (
            f"catalog-{_slug(node_type)}-"
            f"{type_counts[node_type]:02d}"
        )
        node_id_map[str(node.id or "")] = stable_id
        node.id = stable_id
    for index, edge in enumerate(edges, start=1):
        edge.id = f"catalog-edge-{index:02d}"
        edge.source_node_id = node_id_map[edge.source_node_id]
        edge.target_node_id = node_id_map[edge.target_node_id]

    result_nodes = [
        node for node in nodes if node.node_type == "result_output"
    ]
    if len(result_nodes) != 1:
        raise ValueError(
            f"Method-flow snippet {normalized_id!r} must contain exactly "
            "one result_output node."
        )
    spec = GraphSpec(
        spec_id=f"graph-builtin-snippet-{_slug(normalized_id)}",
        nodes=nodes,
        edges=edges,
        cv_mode="general",
        execution_family="frame",
        output_binding=GraphOutputBinding(
            result_node_id=result_nodes[0].id,
        ),
        metadata={
            "comment_frames": [
                serialize_comment_frame(frame)
                for frame in tuple(package.frames or ())
            ],
        },
    )
    spec = reconcile_graph_node_contracts(spec).spec
    spec.metadata = {
        **dict(spec.metadata or {}),
        "native_recipe": {
            "registry_id": METHOD_GRAPH_SNIPPET_REGISTRY_ID,
            "preset_id": normalized_id,
            "spec_id": spec.spec_id,
            "spec_version": METHOD_GRAPH_SNIPPET_SPEC_VERSION,
            "spec_digest": graph_spec_semantic_digest(spec),
        },
    }
    return spec


def builtin_method_graph_native_ref(snippet_id: str) -> dict[str, str]:
    spec = build_builtin_method_graph_spec(snippet_id)
    return dict(spec.metadata["native_recipe"])


def lower_method_graph_recipe(
    task: TaskDefinition,
    recipe: RecipeDefinition,
    *,
    cv_mode: str | None = None,
    parameter_values: Mapping[str, Any] | None = None,
) -> GraphSpec:
    if recipe.kind is not RecipeKind.METHOD_GRAPH:
        raise ValueError(
            f"Recipe {recipe.recipe_id!r} is not a processing graph."
        )
    requested_mode = parse_app_mode(cv_mode or recipe.cv_modes[0]).value
    if requested_mode not in task.cv_modes or requested_mode not in recipe.cv_modes:
        raise ValueError(
            f"CV mode {requested_mode!r} is not shared by task and recipe."
        )
    native_ref = dict(recipe.native_ref or {})
    if native_ref.get("registry_id") != METHOD_GRAPH_SNIPPET_REGISTRY_ID:
        raise ValueError(
            f"Recipe {recipe.recipe_id!r} does not reference the supported "
            "method-flow snippet registry."
        )
    snippet_id = str(native_ref.get("preset_id") or "").strip()
    try:
        expected_ref = builtin_method_graph_native_ref(snippet_id)
        spec = build_builtin_method_graph_spec(snippet_id)
    except KeyError as exc:
        raise ValueError(
            f"Recipe {recipe.recipe_id!r} references an unknown method-flow "
            f"snippet {snippet_id!r}."
        ) from exc
    if native_ref != expected_ref:
        raise ValueError(
            f"Recipe {recipe.recipe_id!r} has a stale method-flow snippet "
            "reference."
        )
    spec.cv_mode = parse_app_mode(requested_mode).value
    spec = reconcile_graph_node_contracts(spec).spec
    effective_parameters = apply_recipe_parameters(spec, recipe, parameter_values)
    semantic_digest = graph_spec_semantic_digest(spec)
    return attach_catalog_provenance(
        spec,
        task=task,
        recipe=recipe,
        spec_semantic_digest=semantic_digest,
        native_ref=native_ref,
        parameter_values=effective_parameters,
    )


def compile_catalog_method_graph(
    task: TaskDefinition,
    recipe: RecipeDefinition,
    *,
    cv_mode: str | None = None,
    parameter_values: Mapping[str, Any] | None = None,
):
    spec = lower_method_graph_recipe(
        task,
        recipe,
        cv_mode=cv_mode,
        parameter_values=parameter_values,
    )
    compiled = compile_graph_spec(spec)
    expected_identity = build_catalog_binding_identity(
        task_id=task.task_id,
        task_version=task.task_version,
        recipe_id=recipe.recipe_id,
        recipe_version=recipe.recipe_version,
        recipe_digest=recipe.digest,
    )
    if (
        compiled.catalog_binding.state
        is not CVCatalogBindingState.RESOLVED
        or compiled.catalog_binding.identity != expected_identity
    ):
        raise ValueError(
            "Catalog method-graph identity was not preserved by the compiler."
        )
    return compiled


def _slug(value: str) -> str:
    normalized = re.sub(r"[^a-z0-9]+", "-", str(value or "").lower())
    return normalized.strip("-") or "item"


__all__ = [
    "METHOD_GRAPH_SNIPPET_REGISTRY_ID",
    "METHOD_GRAPH_SNIPPET_SPEC_VERSION",
    "build_builtin_method_graph_spec",
    "builtin_method_graph_native_ref",
    "compile_catalog_method_graph",
    "lower_method_graph_recipe",
]
