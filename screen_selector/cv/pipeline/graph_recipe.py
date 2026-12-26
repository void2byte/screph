"""Lower a method-flow GraphSpec into an execution recipe."""

from __future__ import annotations

from typing import Any, Mapping

from screen_selector.cv.pipeline.compiled_values import (
    materialize_compiled_value,
)
from screen_selector.cv.pipeline.method_graph_ui.compiler import (
    compile_graph_spec,
)
from screen_selector.cv.pipeline.method_graph_ui.models import (
    GRAPH_SCHEMA_VERSION,
    GraphNodeRole,
    GraphSpec,
)
from screen_selector.cv.pipeline.spec_identity import (
    CVCatalogBindingState,
    catalog_provenance_from_metadata,
)
from screen_selector.cv.result_store.execution_recipe import (
    CVExecutionRecipeBuilder,
    CVExecutionRecipeEdge,
    CVExecutionRecipeGraph,
    CVExecutionRecipeInput,
    CVExecutionRecipeNodeKind,
)


def _port_contract(port: Any) -> dict[str, Any]:
    return {
        "key": str(getattr(port, "key", "") or ""),
        "kind": str(getattr(port, "kind", "") or ""),
        "optional": bool(getattr(port, "optional", False)),
        "multi_input": bool(getattr(port, "multi_input", False)),
    }


def build_graph_execution_recipe(
    *,
    builder: CVExecutionRecipeBuilder,
    spec: GraphSpec,
    input_contract: CVExecutionRecipeInput,
    recipe_id: str,
    cv_mode: str,
    lineage: Any,
    settings_snapshot: Mapping[str, Any],
    presentation: bool,
) -> CVExecutionRecipeGraph:
    """Capture the exact reachable graph plus one explicit result binding."""

    compiled_plan = compile_graph_spec(spec)
    if presentation:
        from .method_graph_ui.validation import analyze_presentation_graph_spec
        decision = analyze_presentation_graph_spec(spec)
        if not decision.allowed:
            raise ValueError(f"{decision.code}: {decision.message}")
    if compiled_plan.execution_family != "frame":
        raise ValueError(
            "method-flow execution recipe requires execution_family='frame'; "
            "temporal graphs must use the temporal runtime"
        )
    if not compiled_plan.compatible:
        raise ValueError(
            "method-flow execution recipe requires a compatible compiled plan"
        )
    requested_cv_mode = str(cv_mode or "").strip().lower()
    if requested_cv_mode != compiled_plan.cv_mode:
        raise ValueError(
            "method-flow recipe cv_mode does not match the compiled plan: "
            f"requested={requested_cv_mode!r}, "
            f"compiled={compiled_plan.cv_mode!r}"
        )
    cv_mode = compiled_plan.cv_mode
    authoring_spec_id = compiled_plan.authoring_spec_id
    authoring_semantic_revision = (
        compiled_plan.authoring_semantic_revision
    )
    authoring_semantic_digest = compiled_plan.authoring_semantic_digest
    catalog_binding = compiled_plan.catalog_binding
    enabled_nodes = {
        str(node.node_id): node
        for node in compiled_plan.nodes
    }
    enabled_edges = list(compiled_plan.edges)
    output_binding = compiled_plan.output_binding
    result_sink = enabled_nodes.get(output_binding.result_node_id)
    if (
        result_sink is None
        or str(result_sink.node_type or "") != "result_output"
    ):
        raise ValueError(
            "execution recipe graph output binding requires one enabled "
            "result_output"
        )
    preview_sinks = []
    if output_binding.preview_node_id:
        preview_sink = enabled_nodes.get(output_binding.preview_node_id)
        if (
            preview_sink is None
            or str(preview_sink.node_type or "") != "preview_output"
        ):
            raise ValueError(
                "execution recipe graph output binding references an invalid "
                "preview_output"
            )
        preview_sinks.append(preview_sink)
    incoming_edges: dict[str, list[Any]] = {}
    for edge in enabled_edges:
        incoming_edges.setdefault(
            str(edge.target_node_id),
            [],
        ).append(edge)

    reachable_ids = {
        str(result_sink.node_id),
        *(str(node.node_id) for node in preview_sinks),
    }
    pending = list(reachable_ids)
    while pending:
        target_id = pending.pop()
        for edge in incoming_edges.get(target_id, ()):
            source_id = str(edge.source_node_id)
            if source_id not in reachable_ids:
                reachable_ids.add(source_id)
                pending.append(source_id)

    reachable_edges = [
        edge
        for edge in enabled_edges
        if str(edge.source_node_id) in reachable_ids
        and str(edge.target_node_id) in reachable_ids
    ]
    operation_nodes = [
        node
        for node_id, node in enabled_nodes.items()
        if node_id in reachable_ids
        and GraphNodeRole(node.role) in {GraphNodeRole.METHOD, GraphNodeRole.CONTROL}
    ]
    if not operation_nodes:
        raise ValueError("execution recipe graph must contain an operation node")

    recipe_edges = tuple(
        CVExecutionRecipeEdge(
            str(edge.source_node_id),
            str(edge.source_port_key or "output"),
            str(edge.target_node_id),
            str(edge.target_port_key or "input"),
        )
        for edge in reachable_edges
    )
    incoming_ids: dict[str, list[str]] = {
        node_id: [] for node_id in reachable_ids
    }
    for edge in reachable_edges:
        incoming_ids[str(edge.target_node_id)].append(
            str(edge.source_node_id)
        )

    kind_by_role = {
        GraphNodeRole.METHOD: CVExecutionRecipeNodeKind.METHOD,
        GraphNodeRole.CONTROL: CVExecutionRecipeNodeKind.GRAPH_CONTROL,
        GraphNodeRole.UTILITY: CVExecutionRecipeNodeKind.GRAPH_UTILITY,
        GraphNodeRole.SINK: CVExecutionRecipeNodeKind.GRAPH_SINK,
    }
    nodes: list[dict[str, Any]] = []
    for node in compiled_plan.nodes:
        node_id = str(node.node_id)
        if node_id not in reachable_ids:
            continue
        role = GraphNodeRole(node.role)
        kind = kind_by_role.get(
            role,
            (
                CVExecutionRecipeNodeKind.SOURCE
                if str(node.node_type or "") == "source_image"
                else CVExecutionRecipeNodeKind.GRAPH_SOURCE
            ),
        )
        upstream = tuple(sorted(set(incoming_ids[node_id])))
        if (
            kind is CVExecutionRecipeNodeKind.SOURCE
            and str(node.node_type or "") == "source_image"
        ):
            upstream = (input_contract.input_id,)
        output_kinds = tuple(
            str(getattr(port, "kind", "") or "")
            for port in (node.outputs or ())
            if str(getattr(port, "kind", "") or "")
        )
        output_kind = (
            output_kinds[0]
            if len(output_kinds) == 1
            else "multi_payload" if output_kinds else "result"
        )
        node_params = {
            "graph_node_type": str(node.node_type or ""),
            "graph_role": role.value,
            "enabled": True,
            "input_ports": [
                _port_contract(port) for port in (node.inputs or ())
            ],
            "output_ports": [
                _port_contract(port) for port in (node.outputs or ())
            ],
        }
        if role is not GraphNodeRole.METHOD:
            node_params["params"] = materialize_compiled_value(
                node.canonical_params
            )
        nodes.append(
            {
                "node_id": node_id,
                "kind": kind,
                "method_key": (
                    str(node.node_type or "")
                    if role is GraphNodeRole.METHOD
                    else ""
                ),
                "params": (
                    materialize_compiled_value(node.canonical_params)
                    if role is GraphNodeRole.METHOD
                    else {}
                ),
                "input_ids": upstream,
                "output_kind": output_kind,
                "node_params": node_params,
            }
        )

    output_node_id = "method_flow_output"
    while output_node_id in enabled_nodes:
        output_node_id = f"_{output_node_id}"
    output_inputs = (
        str(result_sink.node_id),
        *(str(node.node_id) for node in preview_sinks),
    )
    nodes.append(
        {
            "node_id": output_node_id,
            "kind": CVExecutionRecipeNodeKind.OUTPUT,
            "input_ids": tuple(dict.fromkeys(output_inputs)),
            "output_kind": "result",
            "node_params": {
                "operation": "method_flow_output_binding",
                "result_sink_node_id": str(result_sink.node_id),
                "preview_sink_node_ids": [
                    str(node.node_id) for node in preview_sinks
                ],
            },
        }
    )
    execution_settings = {
        "spec_kind": spec.spec_kind.value,
        "authoring_spec_id": authoring_spec_id,
        "authoring_semantic_revision": authoring_semantic_revision,
        "authoring_semantic_digest": authoring_semantic_digest,
        "compiled_plan_schema_version": (
            compiled_plan.plan_schema_version
        ),
        "compiled_plan_digest": compiled_plan.plan_digest,
        "graph_version": int(spec.version or 1),
        "graph_schema_version_semver": GRAPH_SCHEMA_VERSION,
        "execution_family": compiled_plan.execution_family,
        "reachable_node_ids": sorted(reachable_ids),
        "reachable_edge_ids": sorted(
            str(edge.id) for edge in reachable_edges
        ),
    }
    if catalog_binding.state is CVCatalogBindingState.RESOLVED:
        catalog_provenance = catalog_provenance_from_metadata(
            spec.metadata,
            authored_semantic_digest=authoring_semantic_digest,
            authored_steps={node.id: node.params for node in spec.nodes if node.enabled},
        )
        if catalog_provenance:
            execution_settings["catalog_provenance"] = catalog_provenance
    return builder.build_method_graph(
        recipe_id=recipe_id,
        cv_mode=cv_mode,
        lineage=lineage,
        settings_snapshot=settings_snapshot,
        resources={},
        presentation=presentation,
        inputs=(input_contract,),
        nodes=nodes,
        edges=recipe_edges,
        execution_settings=execution_settings,
        declared_output_contract={
            "root_node_id": output_node_id,
            "data_kind": "result",
            "result_sink_node_id": str(result_sink.node_id),
            "preview_sink_node_ids": [
                str(node.node_id) for node in preview_sinks
            ],
            "compiled_result_binding": (
                compiled_plan.result_binding.to_dict()
            ),
        },
        reproducibility={
            **catalog_binding.to_reproducibility(),
            # A resolved catalog does not qualify the executing implementation.
            "status": "non_reproducible",
            "issues": [
                *catalog_binding.issues,
                "implementation_identity_unresolved",
            ],
        },
        root_node_id=output_node_id,
    )
