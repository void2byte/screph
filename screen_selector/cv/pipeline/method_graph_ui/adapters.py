from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set

from ..models import PipelineSpec, StepSpec, new_step
from ..registry import merge_params_with_defaults
from .catalog import build_graph_node, get_graph_node_catalog, get_graph_node_descriptor
from .compiler import compile_graph_spec
from .models import GraphSpec, new_graph_edge


@dataclass
class GraphToPipelineConversion:
    spec: Optional[PipelineSpec] = None
    compatible: bool = True
    issues: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


def _find_output_port_key(node, kind: str) -> Optional[str]:
    for port in (node.outputs or ()):
        if str(port.kind or "") == str(kind or ""):
            return port.key
    return None


def _find_input_port_key(node, kind: str) -> Optional[str]:
    for port in (node.inputs or ()):
        if str(port.kind or "") == str(kind or ""):
            return port.key
    return None


def pipeline_spec_to_graph_spec(spec: PipelineSpec) -> GraphSpec:
    graph = GraphSpec(
        version=1,
        auto_apply_auto_tune=bool(getattr(spec, "auto_apply_auto_tune", False)),
        metadata={"origin": "pipeline_spec"},
    )
    source_image = build_graph_node(
        "source_image",
        node_id="graph-source-image",
        position=(40.0, 80.0),
    )
    source_prompt = build_graph_node(
        "source_point_prompt",
        node_id="graph-source-point-prompt",
        position=(40.0, 240.0),
    )
    sink = build_graph_node(
        "result_output",
        node_id="graph-result-output",
        position=(980.0, 80.0),
    )
    graph.nodes.extend([source_image, source_prompt])

    latest_provider_by_kind: Dict[str, str] = {
        "image": source_image.id,
        "point_prompt": source_prompt.id,
    }
    node_by_id = {
        source_image.id: source_image,
        source_prompt.id: source_prompt,
    }

    x = 260.0
    y = 80.0
    for step in (spec.steps or []):
        if not isinstance(step, StepSpec):
            continue
        node = build_graph_node(
            step.type,
            node_id=str(step.id or ""),
            enabled=bool(getattr(step, "enabled", True)),
            params=merge_params_with_defaults(step.type, dict(step.params or {})),
            position=(x, y),
            metadata={
                "origin": "pipeline_step",
                "step_id": str(step.id or ""),
            },
        )
        graph.nodes.append(node)
        node_by_id[node.id] = node

        for input_port in (node.inputs or ()):
            if bool(input_port.optional):
                continue
            source_node_id = latest_provider_by_kind.get(str(input_port.kind or ""))
            if not source_node_id:
                continue
            source_node = node_by_id.get(source_node_id)
            if source_node is None:
                continue
            source_port_key = _find_output_port_key(source_node, input_port.kind)
            if not source_port_key:
                continue
            graph.edges.append(
                new_graph_edge(
                    source_node_id=source_node_id,
                    source_port_key=source_port_key,
                    target_node_id=node.id,
                    target_port_key=input_port.key,
                )
            )

        for output_port in (node.outputs or ()):
            latest_provider_by_kind[str(output_port.kind or "")] = node.id

        if "mask" in latest_provider_by_kind and any(
            port.kind == "image" for port in (node.inputs or ())
        ):
            import_notes = list(node.metadata.get("import_notes", []) or [])
            import_notes.append(
                "Linear pipeline import may rely on implicit masked ROI semantics."
            )
            node.metadata["import_notes"] = import_notes

        x += 220.0
        if x > 900.0:
            x = 260.0
            y += 170.0

    sink_inputs_added = 0
    for kind in ("mask", "contours", "detections", "elements", "text"):
        source_node_id = latest_provider_by_kind.get(kind)
        source_node = node_by_id.get(source_node_id or "")
        if source_node is None or source_node.id.startswith("graph-source-"):
            continue
        source_port_key = _find_output_port_key(source_node, kind)
        target_port_key = _find_input_port_key(sink, kind)
        if not source_port_key or not target_port_key:
            continue
        graph.edges.append(
            new_graph_edge(
                source_node_id=source_node.id,
                source_port_key=source_port_key,
                target_node_id=sink.id,
                target_port_key=target_port_key,
            )
        )
        sink_inputs_added += 1
    if sink_inputs_added:
        graph.nodes.append(sink)
    return graph


def graph_spec_to_pipeline_spec(spec: GraphSpec) -> GraphToPipelineConversion:
    plan = compile_graph_spec(spec)
    conversion = GraphToPipelineConversion(
        compatible=bool(plan.compatible and plan.linear_pipeline_exportable),
        issues=list(plan.issues),
        warnings=list(plan.warnings),
    )
    if not plan.compatible:
        conversion.issues.append(
            "Graph is not valid enough to export to linear pipeline."
        )
        return conversion
    if not plan.linear_pipeline_exportable:
        conversion.compatible = False
        conversion.issues.append(
            "Graph contains branching, utility/control nodes, or non-linear links and cannot be exported as PipelineSpec."
        )
        return conversion

    nodes_by_id = {node.id: node for node in (spec.nodes or [])}
    steps: List[StepSpec] = []
    for node_id in plan.ordered_method_node_ids:
        node = nodes_by_id.get(node_id)
        if node is None:
            continue
        descriptor = get_graph_node_descriptor(node.node_type)
        if descriptor is None or bool(getattr(descriptor, "structural", False)):
            conversion.compatible = False
            conversion.issues.append(
                f'Unsupported graph node in linear export: "{node.node_type}".'
            )
            return conversion
        steps.append(
            new_step(
                node.node_type,
                merge_params_with_defaults(node.node_type, dict(node.params or {})),
            )
        )
        steps[-1].id = node.id
        steps[-1].enabled = bool(getattr(node, "enabled", True))

    conversion.spec = PipelineSpec(
        steps=steps,
        auto_apply_auto_tune=bool(getattr(spec, "auto_apply_auto_tune", False)),
    )
    return conversion


def get_available_graph_node_types() -> Set[str]:
    return set(get_graph_node_catalog().keys())
