from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, Tuple

from ...methods.core.registry import get_pipeline_methods
from ...methods.core.types import CVMethodDescriptor
from ..registry import get_step_title, merge_params_with_defaults
from .models import GraphNodeRole, GraphNodeSpec, GraphPortSpec, new_graph_node


@dataclass(frozen=True)
class GraphNodeDescriptor:
    node_type: str
    title: str
    role: GraphNodeRole | str
    category: str = "general"
    inputs: Tuple[GraphPortSpec, ...] = ()
    outputs: Tuple[GraphPortSpec, ...] = ()
    structural: bool = False
    runtime_supported: bool = True
    runtime_note: str = ""
    terminal: bool = False
    default_params: Dict[str, object] = field(default_factory=dict)


def _normalize_kind(kind) -> str:
    return str(getattr(kind, "value", kind) or "").strip()


def _graph_port_from_cv(port) -> GraphPortSpec:
    return GraphPortSpec(
        key=str(getattr(port, "key", "") or "").strip(),
        kind=_normalize_kind(getattr(port, "kind", "")),
        label=str(getattr(port, "label", "") or ""),
        optional=bool(getattr(port, "optional", False)),
        description=str(getattr(port, "description", "") or ""),
    )


def _make_descriptor(
    node_type: str,
    title: str,
    *,
    role: GraphNodeRole | str,
    category: str = "graph",
    inputs: Iterable[GraphPortSpec] = (),
    outputs: Iterable[GraphPortSpec] = (),
    structural: bool = True,
    runtime_supported: bool = True,
    runtime_note: str = "",
    terminal: bool = False,
    default_params: Dict[str, object] | None = None,
) -> GraphNodeDescriptor:
    return GraphNodeDescriptor(
        node_type=str(node_type or "").strip(),
        title=str(title or node_type or "").strip(),
        role=role,
        category=str(category or "graph"),
        inputs=tuple(inputs or ()),
        outputs=tuple(outputs or ()),
        structural=bool(structural),
        runtime_supported=bool(runtime_supported),
        runtime_note=str(runtime_note or ""),
        terminal=bool(terminal),
        default_params=dict(default_params or {}),
    )


def _build_structural_catalog() -> Dict[str, GraphNodeDescriptor]:
    image_out = (GraphPortSpec("image", "image", "Image"),)
    mask_out = (GraphPortSpec("mask", "mask", "Mask"),)
    bool_out = (GraphPortSpec("value", "bool", "Value"),)
    preview_inputs = (
        GraphPortSpec("image", "image", "Image", optional=True),
        GraphPortSpec("mask", "mask", "Mask", optional=True),
        GraphPortSpec("contours", "contours", "Contours", optional=True),
        GraphPortSpec("detections", "detections", "Detections", optional=True),
        GraphPortSpec("elements", "elements", "Elements", optional=True),
        GraphPortSpec("text", "text", "Text", optional=True),
        GraphPortSpec("preview", "preview", "Preview", optional=True),
    )
    return {
        "source_image": _make_descriptor(
            "source_image",
            "Input Image",
            role=GraphNodeRole.SOURCE,
            outputs=image_out,
        ),
        "source_point_prompt": _make_descriptor(
            "source_point_prompt",
            "Point Prompt",
            role=GraphNodeRole.SOURCE,
            outputs=(GraphPortSpec("point", "point_prompt", "Point Prompt"),),
        ),
        "const_bool": _make_descriptor(
            "const_bool",
            "Boolean",
            role=GraphNodeRole.SOURCE,
            outputs=bool_out,
            default_params={"value": False},
        ),
        "reroute_image": _make_descriptor(
            "reroute_image",
            "Reroute Image",
            role=GraphNodeRole.UTILITY,
            inputs=(GraphPortSpec("image_in", "image", "In"),),
            outputs=(GraphPortSpec("image_out", "image", "Out"),),
        ),
        "reroute_mask": _make_descriptor(
            "reroute_mask",
            "Reroute Mask",
            role=GraphNodeRole.UTILITY,
            inputs=(GraphPortSpec("mask_in", "mask", "In"),),
            outputs=(GraphPortSpec("mask_out", "mask", "Out"),),
        ),
        "reroute_contours": _make_descriptor(
            "reroute_contours",
            "Reroute Contours",
            role=GraphNodeRole.UTILITY,
            inputs=(GraphPortSpec("contours_in", "contours", "In"),),
            outputs=(GraphPortSpec("contours_out", "contours", "Out"),),
        ),
        "merge_image": _make_descriptor(
            "merge_image",
            "Merge Image",
            role=GraphNodeRole.CONTROL,
            inputs=(
                GraphPortSpec("image_a", "image", "A"),
                GraphPortSpec("image_b", "image", "B"),
            ),
            outputs=image_out,
            runtime_supported=True,
            runtime_note="Merge combines both image branches into a single image output.",
        ),
        "merge_mask": _make_descriptor(
            "merge_mask",
            "Merge Mask",
            role=GraphNodeRole.CONTROL,
            inputs=(
                GraphPortSpec("mask_a", "mask", "A"),
                GraphPortSpec("mask_b", "mask", "B"),
            ),
            outputs=mask_out,
            runtime_supported=True,
            runtime_note="Merge combines both mask branches into a single mask output.",
        ),
        "if_image": _make_descriptor(
            "if_image",
            "If (Image)",
            role=GraphNodeRole.CONTROL,
            inputs=(
                GraphPortSpec("condition", "bool", "Condition"),
                GraphPortSpec("true_image", "image", "True"),
                GraphPortSpec("false_image", "image", "False"),
            ),
            outputs=image_out,
            runtime_supported=True,
            runtime_note="Conditional branch selects either true_image or false_image.",
        ),
        "if_mask": _make_descriptor(
            "if_mask",
            "If (Mask)",
            role=GraphNodeRole.CONTROL,
            inputs=(
                GraphPortSpec("condition", "bool", "Condition"),
                GraphPortSpec("true_mask", "mask", "True"),
                GraphPortSpec("false_mask", "mask", "False"),
            ),
            outputs=mask_out,
            runtime_supported=True,
            runtime_note="Conditional branch selects either true_mask or false_mask.",
        ),
        "preview_output": _make_descriptor(
            "preview_output",
            "Preview",
            role=GraphNodeRole.SINK,
            inputs=preview_inputs,
            outputs=(),
        ),
        "result_output": _make_descriptor(
            "result_output",
            "Result Output",
            role=GraphNodeRole.SINK,
            inputs=preview_inputs,
            outputs=(),
            terminal=True,
        ),
    }


def _method_to_graph_descriptor(
    method_descriptor: CVMethodDescriptor,
    default_params: Dict[str, object],
) -> GraphNodeDescriptor:
    step_type = str(getattr(method_descriptor, "step_type", "") or "").strip()
    return GraphNodeDescriptor(
        node_type=step_type,
        title=str(getattr(method_descriptor, "display_name", "") or get_step_title(step_type)),
        role=GraphNodeRole.METHOD,
        category=str(getattr(method_descriptor, "category", "method") or "method"),
        inputs=tuple(_graph_port_from_cv(port) for port in getattr(method_descriptor, "inputs", ())),
        outputs=tuple(_graph_port_from_cv(port) for port in getattr(method_descriptor, "outputs", ())),
        structural=False,
        runtime_supported=True,
        runtime_note="",
        terminal=bool(getattr(method_descriptor, "terminal_in_pipeline", False)),
        default_params=dict(default_params or {}),
    )


def get_graph_node_catalog() -> Dict[str, GraphNodeDescriptor]:
    catalog = dict(_build_structural_catalog())
    for method in get_pipeline_methods():
        descriptor = method.get_descriptor()
        step_type = str(getattr(descriptor, "step_type", "") or "").strip()
        if not step_type:
            continue
        catalog[step_type] = _method_to_graph_descriptor(
            descriptor,
            merge_params_with_defaults(step_type, {}),
        )
    return catalog


def get_graph_node_descriptor(node_type: str) -> GraphNodeDescriptor | None:
    return get_graph_node_catalog().get(str(node_type or "").strip())


def build_graph_node(
    node_type: str,
    *,
    node_id: str | None = None,
    title: str | None = None,
    enabled: bool = True,
    params: Dict[str, object] | None = None,
    position: tuple[float, float] = (0.0, 0.0),
    metadata: Dict[str, object] | None = None,
) -> GraphNodeSpec:
    descriptor = get_graph_node_descriptor(node_type)
    if descriptor is None:
        return new_graph_node(
            node_type=str(node_type or "").strip(),
            title=str(title or node_type or "").strip(),
            node_id=node_id,
            enabled=enabled,
            params=dict(params or {}),
            position=position,
            metadata=dict(metadata or {}),
        )
    merged_params = dict(descriptor.default_params or {})
    merged_params.update(dict(params or {}))
    return new_graph_node(
        node_type=descriptor.node_type,
        title=str(title or descriptor.title),
        role=descriptor.role,
        enabled=enabled,
        params=merged_params,
        inputs=descriptor.inputs,
        outputs=descriptor.outputs,
        position=position,
        metadata=dict(metadata or {}),
        node_id=node_id,
    )
