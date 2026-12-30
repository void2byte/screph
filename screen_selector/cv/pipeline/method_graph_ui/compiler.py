from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Dict, Mapping, Tuple

from ...methods.core.contracts import CVSpatialBehavior
from ...methods.core import registry as method_registry
from ..compiled_values import (
    freeze_compiled_value,
    materialize_compiled_value,
)
from ..result_binding import (
    CompiledResultBinding,
    compiled_payload_binding,
)
from .catalog import (
    get_graph_node_catalog,
    graph_spec_cv_mode,
    reconcile_graph_node_contracts,
)
from .conversion import (
    ConversionCategory,
    ConversionDiagnostic,
    ConversionTarget,
)
from .parameter_validation import validate_graph_node_params
from .composition_projection import semantic_node_params
from .models import (
    graph_edge_order_key,
    GraphNodeRole,
    GraphOutputBinding,
    GraphSpec,
    graph_node_is_active_for_spec,
    graph_spec_semantic_digest,
    resolve_graph_output_binding,
)
from .execution_scope import active_graph_edges
from .validation import GraphValidationReport, analyze_graph_spec
from ..spec_identity import (
    CVCatalogBinding,
    catalog_binding_from_metadata,
)
from screph_process.messages import translate


COMPILED_GRAPH_PLAN_SCHEMA_VERSION = "0.4.0"


@dataclass(frozen=True)
class CompiledGraphPort:
    key: str
    kind: str
    label: str = ""
    optional: bool = False
    multi_input: bool = False

    def to_digest_payload(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "kind": self.kind,
            "optional": self.optional,
            "multi_input": self.multi_input,
        }


@dataclass(frozen=True)
class CompiledGraphEdge:
    edge_id: str
    source_node_id: str
    source_port_key: str
    target_node_id: str
    target_port_key: str
    input_order: int

    @property
    def id(self) -> str:
        return self.edge_id

    def to_digest_payload(self) -> dict[str, Any]:
        return {
            "edge_id": self.edge_id,
            "input_order": self.input_order,
            "source_node_id": self.source_node_id,
            "source_port_key": self.source_port_key,
            "target_node_id": self.target_node_id,
            "target_port_key": self.target_port_key,
        }


@dataclass(frozen=True)
class CompiledGraphNode:
    node_id: str
    node_type: str
    title: str
    role: str
    implementation: Any = field(
        default=None,
        repr=False,
        compare=False,
    )
    runtime_supported: bool = True
    runtime_note: str = ""
    spatial_behavior: CVSpatialBehavior = field(
        default_factory=CVSpatialBehavior
    )
    canonical_params: Mapping[str, Any] = field(default_factory=dict)
    inputs: Tuple[CompiledGraphPort, ...] = ()
    outputs: Tuple[CompiledGraphPort, ...] = ()

    @property
    def id(self) -> str:
        return self.node_id

    @property
    def params(self) -> Mapping[str, Any]:
        return self.canonical_params

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "canonical_params",
            freeze_compiled_value(dict(self.canonical_params or {})),
        )
        object.__setattr__(self, "inputs", tuple(self.inputs or ()))
        object.__setattr__(self, "outputs", tuple(self.outputs or ()))

    def to_digest_payload(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "node_type": self.node_type,
            "role": self.role,
            "runtime_supported": self.runtime_supported,
            "canonical_params": semantic_node_params(self.node_type, materialize_compiled_value(self.canonical_params)),
            "inputs": [port.to_digest_payload() for port in self.inputs],
            "outputs": [port.to_digest_payload() for port in self.outputs],
            "spatial_behavior": self.spatial_behavior.to_dict(),
        }


@dataclass(frozen=True)
class CompiledGraphPlan:
    compatible: bool = True
    ordered_node_ids: Tuple[str, ...] = ()
    ordered_method_node_ids: Tuple[str, ...] = ()
    nodes: Tuple[CompiledGraphNode, ...] = ()
    edges: Tuple[CompiledGraphEdge, ...] = ()
    issues: Tuple[str, ...] = ()
    warnings: Tuple[str, ...] = ()
    linear_pipeline_exportable: bool = False
    linear_export_diagnostics: Tuple[ConversionDiagnostic, ...] = ()
    output_binding: GraphOutputBinding = field(
        default_factory=GraphOutputBinding
    )
    result_binding: CompiledResultBinding = field(
        default_factory=lambda: CompiledResultBinding("", "")
    )
    authoring_spec_id: str = ""
    authoring_semantic_revision: int = 0
    authoring_semantic_digest: str = ""
    cv_mode: str = ""
    execution_family: str = ""
    catalog_binding: CVCatalogBinding = field(
        default_factory=CVCatalogBinding
    )
    plan_schema_version: str = COMPILED_GRAPH_PLAN_SCHEMA_VERSION
    plan_digest: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "ordered_node_ids",
            tuple(str(item or "") for item in self.ordered_node_ids),
        )
        object.__setattr__(
            self,
            "ordered_method_node_ids",
            tuple(str(item or "") for item in self.ordered_method_node_ids),
        )
        object.__setattr__(self, "nodes", tuple(self.nodes or ()))
        object.__setattr__(self, "edges", tuple(self.edges or ()))
        object.__setattr__(
            self,
            "issues",
            tuple(str(item or "") for item in self.issues),
        )
        object.__setattr__(
            self,
            "warnings",
            tuple(str(item or "") for item in self.warnings),
        )
        object.__setattr__(
            self,
            "linear_export_diagnostics",
            tuple(self.linear_export_diagnostics or ()),
        )
        expected_digest = compiled_graph_plan_digest(self)
        if self.plan_digest and self.plan_digest != expected_digest:
            raise ValueError(
                "Compiled graph plan digest does not match its payload."
            )
        if not self.plan_digest:
            object.__setattr__(
                self,
                "plan_digest",
                expected_digest,
            )

    def to_digest_payload(self) -> dict[str, Any]:
        return {
            "plan_schema_version": self.plan_schema_version,
            "authoring_semantic_digest": self.authoring_semantic_digest,
            "cv_mode": self.cv_mode,
            "execution_family": self.execution_family,
            "catalog_binding": self.catalog_binding.to_dict(),
            "compatible": self.compatible,
            "linear_pipeline_exportable": self.linear_pipeline_exportable,
            "linear_export_diagnostics": [
                diagnostic.to_data()
                for diagnostic in self.linear_export_diagnostics
            ],
            "ordered_node_ids": list(self.ordered_node_ids),
            "ordered_method_node_ids": list(
                self.ordered_method_node_ids
            ),
            "nodes": [
                node.to_digest_payload()
                for node in self.nodes
            ],
            "edges": [
                edge.to_digest_payload()
                for edge in self.edges
            ],
            "output_binding": {
                "result_node_id": self.output_binding.result_node_id,
                "preview_node_id": self.output_binding.preview_node_id,
            },
            "result_binding": self.result_binding.to_dict(),
        }


def compiled_graph_plan_digest(plan: CompiledGraphPlan) -> str:
    payload = plan.to_digest_payload()
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def compiled_graph_linear_projection_payload(
    plan: CompiledGraphPlan,
) -> dict[str, Any]:
    """Return execution-only data used to prove a frame-linear projection.

    Structural node ids, edge ids and authoring layout are intentionally
    omitted. Method ids, typed ports, parameters and explicit result bindings
    remain because they affect the linear execution contract.
    """

    nodes_by_id = {node.node_id: node for node in plan.nodes}
    method_ids = {
        node_id
        for node_id in plan.ordered_method_node_ids
        if node_id in nodes_by_id
    }

    def _port_kind(node_id: str, port_key: str, *, outputs: bool) -> str:
        node = nodes_by_id.get(node_id)
        ports = node.outputs if node is not None and outputs else (
            node.inputs if node is not None else ()
        )
        for port in ports:
            if str(port.key or "") == str(port_key or ""):
                return str(port.kind or "")
        return ""

    def _endpoint(node_id: str, port_key: str, *, source: bool) -> dict[str, str]:
        node = nodes_by_id.get(node_id)
        if node_id in method_ids:
            return {
                "role": "method",
                "node_id": node_id,
                "port_key": str(port_key or ""),
                "kind": _port_kind(node_id, port_key, outputs=source),
            }
        return {
            "role": str(node.role if node is not None else ""),
            "node_type": str(node.node_type if node is not None else ""),
            "port_key": str(port_key or ""),
            "kind": _port_kind(node_id, port_key, outputs=source),
        }

    methods = []
    for node_id in plan.ordered_method_node_ids:
        node = nodes_by_id.get(node_id)
        if node is None:
            continue
        methods.append(
            {
                "node_id": node.node_id,
                "node_type": node.node_type,
                "canonical_params": materialize_compiled_value(
                    node.canonical_params
                ),
                "inputs": [
                    port.to_digest_payload()
                    for port in node.inputs
                ],
                "outputs": [
                    port.to_digest_payload()
                    for port in node.outputs
                ],
                "spatial_behavior": node.spatial_behavior.to_dict(),
            }
        )

    edges = [
        {
            "input_order": edge.input_order,
            "source": _endpoint(
                edge.source_node_id,
                edge.source_port_key,
                source=True,
            ),
            "target": _endpoint(
                edge.target_node_id,
                edge.target_port_key,
                source=False,
            ),
        }
        for edge in plan.edges
        if (
            edge.source_node_id in method_ids
            or edge.target_node_id in method_ids
            or edge.target_node_id == plan.output_binding.result_node_id
        )
    ]
    edges.sort(key=lambda item: json.dumps(item, sort_keys=True))
    result_edges = [
        edge
        for edge in edges
        if edge["target"].get("role") == GraphNodeRole.SINK.value
    ]
    return {
        "cv_mode": plan.cv_mode,
        "execution_family": plan.execution_family,
        "methods": methods,
        "edges": edges,
        "result_edges": result_edges,
        "explicit_preview_binding": bool(
            plan.output_binding.preview_node_id
        ),
    }


def compiled_graph_linear_projection_digest(plan: CompiledGraphPlan) -> str:
    canonical = json.dumps(
        compiled_graph_linear_projection_payload(plan),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _compiled_port(port: Any, *, required_inputs: set[str] | None = None) -> CompiledGraphPort:
    key = str(getattr(port, "key", "") or "").strip()
    return CompiledGraphPort(
        key=key,
        kind=str(getattr(port, "kind", "") or "").strip(),
        label=str(getattr(port, "label", "") or "").strip(),
        optional=(key not in required_inputs if required_inputs is not None
                  else bool(getattr(port, "optional", False))),
        multi_input=bool(getattr(port, "multi_input", False)),
    )


def _count_linear_method_links(spec: GraphSpec) -> tuple[Dict[str, int], Dict[str, int]]:
    incoming_neighbors: Dict[str, set[str]] = {}
    outgoing_neighbors: Dict[str, set[str]] = {}
    node_role_by_id = {
        node.id: str(getattr(node.role, "value", node.role) or "")
        for node in (spec.nodes or [])
        if graph_node_is_active_for_spec(spec, node)
    }
    for edge in (spec.edges or []):
        if not getattr(edge, "enabled", True):
            continue
        src_role = node_role_by_id.get(edge.source_node_id)
        dst_role = node_role_by_id.get(edge.target_node_id)
        if src_role == GraphNodeRole.METHOD.value and dst_role == GraphNodeRole.METHOD.value:
            # Multiple typed payloads between the same two methods are still
            # one linear dependency, not fan-out/fan-in branching.
            outgoing_neighbors.setdefault(edge.source_node_id, set()).add(edge.target_node_id)
            incoming_neighbors.setdefault(edge.target_node_id, set()).add(edge.source_node_id)
    return (
        {node_id: len(neighbors) for node_id, neighbors in incoming_neighbors.items()},
        {node_id: len(neighbors) for node_id, neighbors in outgoing_neighbors.items()},
    )


def compile_graph_spec(spec: GraphSpec, *, target_ids: tuple[str, ...] | None = None) -> CompiledGraphPlan:
    return _compile_graph_spec_with_validation(
        spec,
        analyze_graph_spec(spec, target_ids=target_ids),
    )


def _compile_graph_result_binding(
    nodes: tuple[CompiledGraphNode, ...],
    edges: tuple[CompiledGraphEdge, ...],
    output_binding: GraphOutputBinding,
) -> CompiledResultBinding:
    nodes_by_id = {node.node_id: node for node in nodes}
    payloads = {}
    for channel, sink_id in (
        ("result", output_binding.result_node_id),
        ("preview", output_binding.preview_node_id),
    ):
        if not sink_id:
            continue
        sink = nodes_by_id.get(str(sink_id))
        if sink is None:
            continue
        sink_ports = {port.key: port for port in sink.inputs}
        for edge in edges:
            if edge.target_node_id != sink.node_id:
                continue
            source = nodes_by_id.get(edge.source_node_id)
            source_ports = {
                port.key: port for port in (source.outputs if source else ())
            }
            sink_port = sink_ports.get(edge.target_port_key)
            source_port = source_ports.get(edge.source_port_key)
            kind = str(
                getattr(sink_port, "kind", "")
                or getattr(source_port, "kind", "")
                or ""
            ).strip()
            if not kind:
                continue
            binding = compiled_payload_binding(
                channel=channel,
                sink_port=edge.target_port_key,
                kind=kind,
                producer_id=edge.source_node_id,
                producer_port=edge.source_port_key,
                producer_role=str(
                    getattr(source, "role", "") or "unknown"
                ),
                optional=bool(
                    getattr(source_port, "optional", False)
                ),
            )
            payloads.setdefault(binding.key, binding)
    return CompiledResultBinding(
        result_sink_id=str(output_binding.result_node_id or ""),
        terminal_operation_id=str(output_binding.result_node_id or ""),
        preview_sink_id=str(output_binding.preview_node_id or ""),
        payloads=tuple(payloads.values()),
    )


def _compile_graph_spec_with_validation(
    spec: GraphSpec,
    validation: GraphValidationReport,
) -> CompiledGraphPlan:
    authoring_spec_id = str(spec.spec_id or "")
    authoring_semantic_revision = int(spec.revision.semantic)
    authoring_semantic_digest = graph_spec_semantic_digest(spec)
    catalog_binding = catalog_binding_from_metadata(
        spec.metadata,
        authored_semantic_digest=authoring_semantic_digest,
        authored_steps={node.id: node.params for node in spec.nodes if node.enabled},
    )
    spec = reconcile_graph_node_contracts(spec).spec
    cv_mode = graph_spec_cv_mode(spec)
    execution_family = str(spec.execution_family or "frame").strip()
    catalog = get_graph_node_catalog(cv_mode)
    issues = list(validation.issues)
    warnings = list(validation.warnings)
    compiled_compatible = bool(validation.compatible)
    for node_report in validation.node_reports.values():
        prefix = str(node_report.title or node_report.node_type or node_report.node_id)
        for message in node_report.issues:
            full_message = f"{prefix}: {message}"
            if full_message not in issues:
                issues.append(full_message)
        for message in node_report.warnings:
            full_message = f"{prefix}: {message}"
            if full_message not in warnings:
                warnings.append(full_message)
    enabled_nodes = {
        node.id: node
        for node in (spec.nodes or [])
        if graph_node_is_active_for_spec(spec, node)
    }
    compiled_nodes = []
    ordered_method_node_ids = []

    for node_id in validation.ordered_node_ids:
        node = enabled_nodes.get(node_id)
        if node is None:
            continue
        descriptor = catalog.get(node.node_type)
        role = str(getattr(node.role, "value", node.role) or "")
        runtime_supported = (
            bool(getattr(descriptor, "runtime_supported", True))
            if descriptor
            else False
        )
        runtime_note = (
            str(getattr(descriptor, "runtime_note", "") or "")
            if descriptor
            else "Unknown graph node."
        )
        canonical_params = dict(node.params or {})
        try:
            validate_graph_node_params(node.node_type, canonical_params, cv_mode=cv_mode)
        except (TypeError, ValueError) as exc:
            # Keep the authored draft intact. Invalid parameters are diagnostic
            # placeholders, never executable defaults (NaN cannot enter a digest).
            canonical_params = {}
            runtime_supported = False
            runtime_note = str(exc)
            if validation.node_reports[node_id].in_execution:
                compiled_compatible = False
        implementation = None
        # Sequence resolves providers against the run's temporal registry.
        if execution_family == "frame" and role == GraphNodeRole.METHOD.value:
            implementation = method_registry.get_method_by_step_type(
                node.node_type,
                cv_mode=cv_mode,
            )
            if implementation is None:
                runtime_supported = False
                runtime_note = "CV method implementation is not registered."
                issue = (
                    f'{node.title}: No CV method implementation is registered '
                    f'for step "{node.node_type}".'
                )
                if validation.node_reports[node_id].in_execution:
                    compiled_compatible = False
                    if issue not in issues:
                        issues.append(issue)
                elif issue not in warnings:
                    warnings.append(f"Unused branch: {issue}")
        compiled_nodes.append(
            CompiledGraphNode(
                node_id=node.id,
                node_type=node.node_type,
                title=node.title,
                role=role,
                implementation=implementation,
                runtime_supported=runtime_supported,
                runtime_note=runtime_note,
                spatial_behavior=(
                    descriptor.spatial_behavior
                    if descriptor is not None
                    else CVSpatialBehavior()
                ),
                canonical_params=canonical_params,
                # The selected contours input, reference and logic ports may
                # be mandatory only for this instance of the card.
                inputs=tuple(
                    _compiled_port(port, required_inputs=validation.node_reports[node_id].required_input_ports)
                    for port in tuple(node.inputs or ())
                ),
                outputs=tuple(
                    _compiled_port(port)
                    for port in tuple(node.outputs or ())
                ),
            )
        )
        if role == GraphNodeRole.METHOD.value:
            ordered_method_node_ids.append(node.id)
        if descriptor is not None and not descriptor.runtime_supported and runtime_note:
            warnings.append(f"{node.title}: {runtime_note}")

    incoming, outgoing = _count_linear_method_links(spec)
    method_nodes = [
        node
        for node in enabled_nodes.values()
        if str(getattr(node.role, "value", node.role) or "")
        == GraphNodeRole.METHOD.value
    ]
    linear_export_diagnostics: list[ConversionDiagnostic] = []
    is_linear = execution_family == "frame"
    if execution_family != "frame":
        linear_export_diagnostics.append(
            ConversionDiagnostic(
                code="graph_to_linear_execution_family_unsupported",
                message=(
                    f'Graph execution family "{execution_family}" cannot be '
                    "exported to frame-only PipelineSpec without losing "
                    "temporal lifecycle state."
                ),
                category=ConversionCategory.UNSUPPORTED,
                target=ConversionTarget.FIELD,
                field_path="execution_family",
                recommended_action=(
                    "Keep this graph in the temporal runtime."
                ),
                details={"execution_family": execution_family},
            )
        )
    starts = 0
    for node in method_nodes:
        descriptor = catalog.get(node.node_type)
        linear_issue = ""
        if descriptor and descriptor.terminal and outgoing.get(node.id):
            linear_issue = "This operation must be last in a linear pipeline."
        if node.node_type in {"python_code", "ai_request"}:
            from ...programmable.contracts import resolve_contract
            try:
                contract = resolve_contract(node.params, node.node_type)
            except ValueError as exc:
                linear_issue = str(exc)
            else:
                if not contract.supports_linear:
                    linear_issue = "A linear pipeline cannot represent these named ports."
        if linear_issue:
            is_linear = False
            linear_export_diagnostics.append(ConversionDiagnostic(
                code="graph_to_linear_method_contract_unsupported",
                message=f"{node.title}: {linear_issue}",
                category=ConversionCategory.UNSUPPORTED,
                target=ConversionTarget.NODE, node_ids=(node.id,),
                recommended_action="Keep the graph to preserve its explicit input and output bindings.",
            ))
        in_degree = incoming.get(node.id, 0)
        out_degree = outgoing.get(node.id, 0)
        if in_degree > 1 or out_degree > 1:
            is_linear = False
            linear_export_diagnostics.append(
                ConversionDiagnostic(
                    code="graph_to_linear_branching_method_links",
                    message=(
                        f'Method node "{node.id}" has non-linear method '
                        f"dependencies ({in_degree} incoming, "
                        f"{out_degree} outgoing)."
                    ),
                    category=ConversionCategory.UNSUPPORTED,
                    target=ConversionTarget.NODE,
                    node_ids=(node.id,),
                    recommended_action=(
                        "Remove the branch or keep using the graph runtime."
                    ),
                    details={
                        "incoming_method_count": in_degree,
                        "outgoing_method_count": out_degree,
                    },
                )
            )
        if in_degree == 0:
            starts += 1
    if method_nodes and starts != 1:
        is_linear = False
        linear_export_diagnostics.append(
            ConversionDiagnostic(
                code="graph_to_linear_method_chain_disconnected",
                message=(
                    "Enabled method nodes do not form one sequential chain "
                    f"(found {starts} starts)."
                ),
                category=ConversionCategory.UNSUPPORTED,
                target=ConversionTarget.GRAPH,
                node_ids=tuple(sorted(node.id for node in method_nodes)),
                recommended_action=(
                    "Connect methods as one chain or keep using the graph runtime."
                ),
                details={
                    "method_count": len(method_nodes),
                    "start_count": starts,
                },
            )
        )

    disallowed_roles = {
        GraphNodeRole.CONTROL.value,
        GraphNodeRole.UTILITY.value,
    }
    disallowed_nodes = [
        node
        for node in enabled_nodes.values()
        if str(getattr(node.role, "value", node.role) or "") in disallowed_roles
    ]
    if disallowed_nodes:
        is_linear = False
        linear_export_diagnostics.append(
            ConversionDiagnostic(
                code="graph_to_linear_node_role_unsupported",
                message=(
                    "Linear PipelineSpec cannot represent enabled control or "
                    "utility nodes: "
                    + ", ".join(sorted(node.id for node in disallowed_nodes))
                    + "."
                ),
                category=ConversionCategory.UNSUPPORTED,
                target=ConversionTarget.NODE,
                node_ids=tuple(sorted(node.id for node in disallowed_nodes)),
                recommended_action=(
                    "Replace these nodes with an equivalent method chain or "
                    "keep using the graph runtime."
                ),
            )
        )

    output_binding = resolve_graph_output_binding(spec)
    if execution_family == "frame":
        if output_binding.preview_node_id:
            is_linear = False
            linear_export_diagnostics.append(
                ConversionDiagnostic(
                    code="graph_to_linear_preview_binding_loss",
                    message=(
                        "Graph has an explicit preview output binding that "
                        "cannot be represented by PipelineSpec without "
                        "semantic loss."
                    ),
                    category=ConversionCategory.LOSSY,
                    target=ConversionTarget.FIELD,
                    field_path="output_binding.preview_node_id",
                    node_ids=(output_binding.preview_node_id,),
                    recommended_action=(
                        "Remove the explicit preview binding or keep the graph."
                    ),
                )
            )
        incoming_node_ids: Dict[str, set[str]] = {}
        for edge in (spec.edges or ()):
            if (
                bool(getattr(edge, "enabled", True))
                and str(edge.source_node_id or "") in enabled_nodes
                and str(edge.target_node_id or "") in enabled_nodes
            ):
                incoming_node_ids.setdefault(
                    str(edge.target_node_id or ""),
                    set(),
                ).add(str(edge.source_node_id or ""))
        result_ancestors: set[str] = set()
        pending = [output_binding.result_node_id]
        while pending:
            node_id = pending.pop()
            if not node_id or node_id in result_ancestors:
                continue
            result_ancestors.add(node_id)
            pending.extend(incoming_node_ids.get(node_id, ()))
        unselected_method_ids = sorted(
            node.id for node in method_nodes if node.id not in result_ancestors
        )
        if unselected_method_ids:
            is_linear = False
            message = (
                "Linear export is unavailable because the selected result output "
                "does not include method nodes: "
                + ", ".join(unselected_method_ids)
                + "."
            )
            warnings.append(message)
            linear_export_diagnostics.append(
                ConversionDiagnostic(
                    code="graph_to_linear_unselected_method_nodes",
                    message=message,
                    category=ConversionCategory.LOSSY,
                    target=ConversionTarget.NODE,
                    node_ids=tuple(unselected_method_ids),
                    recommended_action=(
                        "Connect every intended method to the selected result "
                        "path or remove it before export."
                    ),
                )
            )

        latest_provider_by_kind: Dict[str, str] = {}
        for node in enabled_nodes.values():
            if (
                str(getattr(node.role, "value", node.role) or "")
                != GraphNodeRole.SOURCE.value
            ):
                continue
            for port in (node.outputs or ()):
                kind = str(getattr(port, "kind", "") or "").strip()
                if kind:
                    latest_provider_by_kind[kind] = node.id
        for node_id in validation.ordered_node_ids:
            node = enabled_nodes.get(node_id)
            if node is None or (
                str(getattr(node.role, "value", node.role) or "")
                != GraphNodeRole.METHOD.value
            ):
                continue
            output_kinds = {
                str(getattr(port, "kind", "") or "").strip()
                for port in (node.outputs or ())
                if str(getattr(port, "kind", "") or "").strip()
            }
            for kind in output_kinds:
                latest_provider_by_kind[kind] = node.id
            if "image" in output_kinds:
                for derived_kind in (
                    "mask",
                    "contours",
                    "detections",
                    "elements",
                    "text",
                ):
                    if derived_kind not in output_kinds:
                        latest_provider_by_kind.pop(derived_kind, None)

        result_node = enabled_nodes.get(output_binding.result_node_id)
        result_input_kinds = {
            str(getattr(port, "key", "") or "").strip(): str(
                getattr(port, "kind", "") or ""
            ).strip()
            for port in (getattr(result_node, "inputs", ()) or ())
        }
        mismatched_result_providers = []
        mismatched_result_edges = []
        mismatched_result_nodes: set[str] = set()
        for edge in (spec.edges or ()):
            if (
                not bool(getattr(edge, "enabled", True))
                or str(edge.target_node_id or "") != output_binding.result_node_id
            ):
                continue
            kind = result_input_kinds.get(str(edge.target_port_key or ""), "")
            expected_node_id = latest_provider_by_kind.get(kind, "")
            source_node_id = str(edge.source_node_id or "")
            if kind and expected_node_id and source_node_id != expected_node_id:
                mismatched_result_providers.append(
                    f"{kind}: {source_node_id} (expected {expected_node_id})"
                )
                mismatched_result_edges.append(
                    {
                        "edge_id": str(edge.id or ""),
                        "payload_kind": kind,
                        "source_node_id": source_node_id,
                        "expected_node_id": expected_node_id,
                    }
                )
                mismatched_result_nodes.update(
                    {
                        source_node_id,
                        expected_node_id,
                        output_binding.result_node_id,
                    }
                )
        if mismatched_result_providers:
            is_linear = False
            message = (
                "Linear export is unavailable because result output bindings "
                "do not use the final linear payload providers: "
                + ", ".join(sorted(mismatched_result_providers))
                + "."
            )
            warnings.append(message)
            linear_export_diagnostics.append(
                ConversionDiagnostic(
                    code="graph_to_linear_result_provider_mismatch",
                    message=message,
                    category=ConversionCategory.LOSSY,
                    target=ConversionTarget.EDGE,
                    node_ids=tuple(sorted(mismatched_result_nodes)),
                    edge_ids=tuple(
                        sorted(
                            str(item["edge_id"] or "")
                            for item in mismatched_result_edges
                            if str(item["edge_id"] or "")
                        )
                    ),
                    recommended_action=(
                        translate(
                            "CVMessages",
                            "Подключите «Выход результата» к итоговому источнику, "
                            "указанному в диагностике.",
                        )
                    ),
                    details={"mismatches": mismatched_result_edges},
                )
            )

    compiled_edges = tuple(
        CompiledGraphEdge(
            edge_id=str(edge.id or ""),
            source_node_id=str(edge.source_node_id or ""),
            source_port_key=str(edge.source_port_key or ""),
            target_node_id=str(edge.target_node_id or ""),
            target_port_key=str(edge.target_port_key or ""),
            input_order=edge.input_order,
        )
        for edge in sorted(
            (
                edge
                for edge in active_graph_edges(spec)
                if edge.source_node_id in enabled_nodes and edge.target_node_id in enabled_nodes
            ),
            key=graph_edge_order_key,
        )
    )
    compiled_nodes_tuple = tuple(compiled_nodes)
    result_binding = _compile_graph_result_binding(
        compiled_nodes_tuple,
        compiled_edges,
        output_binding,
    )
    return CompiledGraphPlan(
        compatible=compiled_compatible,
        ordered_node_ids=tuple(validation.ordered_node_ids),
        ordered_method_node_ids=tuple(ordered_method_node_ids),
        nodes=compiled_nodes_tuple,
        edges=compiled_edges,
        issues=tuple(issues),
        warnings=tuple(warnings),
        linear_pipeline_exportable=bool(compiled_compatible and is_linear),
        linear_export_diagnostics=tuple(linear_export_diagnostics),
        output_binding=output_binding,
        result_binding=result_binding,
        authoring_spec_id=authoring_spec_id,
        authoring_semantic_revision=authoring_semantic_revision,
        authoring_semantic_digest=authoring_semantic_digest,
        cv_mode=cv_mode.value,
        execution_family=execution_family,
        catalog_binding=catalog_binding,
    )
