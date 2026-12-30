"""Typed executable graph contract for stateful temporal Video CV flows."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import hashlib
import json
from time import perf_counter
from typing import Any, Mapping

from screen_selector.capture.application.temporal_reader import DecodedFramePacket

from .contracts import (
    TemporalExecutionCapability,
    TemporalExecutionContext,
    TemporalObservation,
)
from .output_schema import TemporalOutputSchema


class TemporalPortKind(str, Enum):
    FRAME_STREAM = "frame_stream"
    FRAME_WINDOW = "frame_window"
    OBSERVATION_SERIES = "observation_series"
    EVENT_SERIES = "event_series"
    TRACK_SERIES = "track_series"


@dataclass(frozen=True, slots=True)
class TemporalGraphNode:
    node_id: str
    node_type: str
    provider_id: str = ""
    params: Mapping[str, Any] = field(default_factory=dict)
    input_kind: TemporalPortKind | None = None
    output_kind: TemporalPortKind = TemporalPortKind.OBSERVATION_SERIES
    history_frames: int = 0
    future_frames: int = 0
    supports_live: bool = True
    authoring_node_type: str = ""

    def __post_init__(self) -> None:
        if not self.node_id.strip() or not self.node_type.strip():
            raise ValueError("Temporal graph node id and type are required.")
        if self.history_frames < 0 or self.future_frames < 0:
            raise ValueError("Temporal node history/future requirements must be non-negative.")
        object.__setattr__(self, "params", dict(self.params))


@dataclass(frozen=True, slots=True)
class TemporalGraphEdge:
    source_node_id: str
    target_node_id: str
    kind: TemporalPortKind
    edge_id: str = ""


@dataclass(frozen=True, slots=True)
class TemporalGraphSpec:
    graph_id: str
    nodes: tuple[TemporalGraphNode, ...]
    edges: tuple[TemporalGraphEdge, ...]
    execution_family: str = "temporal"

    def __post_init__(self) -> None:
        if not self.graph_id.strip():
            raise ValueError("Temporal graph id is required.")
        if self.execution_family != "temporal":
            raise ValueError("TemporalGraphSpec execution_family must be 'temporal'.")

    @property
    def linear_export_status(self) -> Mapping[str, Any]:
        return {
            "exportable": False,
            "reason": "Temporal lifecycle and stream ports cannot be represented by PipelineSpec.",
        }


@dataclass(frozen=True, slots=True)
class TemporalGraphValidationIssue:
    code: str
    message: str
    node_id: str = ""


def temporal_graph_plan_payload(spec: TemporalGraphSpec) -> dict[str, Any]:
    return {
        "schema_version": "screph.temporal_graph_plan.v1",
        "graph_id": spec.graph_id,
        "execution_family": spec.execution_family,
        "nodes": [
            {
                "node_id": node.node_id,
                "node_type": node.node_type,
                "authoring_node_type": (
                    node.authoring_node_type or node.node_type
                ),
                "provider_id": node.provider_id,
                "params": dict(node.params),
                "input_kind": (
                    node.input_kind.value if node.input_kind else None
                ),
                "output_kind": node.output_kind.value,
                "history_frames": node.history_frames,
                "future_frames": node.future_frames,
                "supports_live": node.supports_live,
            }
            for node in spec.nodes
        ],
        "edges": [
            {
                "edge_id": edge.edge_id,
                "source_node_id": edge.source_node_id,
                "target_node_id": edge.target_node_id,
                "kind": edge.kind.value,
            }
            for edge in spec.edges
        ],
    }


def temporal_graph_plan_digest(spec: TemporalGraphSpec) -> str:
    encoded = json.dumps(
        temporal_graph_plan_payload(spec),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _source_count_issue(spec: TemporalGraphSpec) -> TemporalGraphValidationIssue | None:
    if sum(node.node_type == "frame_stream_input" for node in spec.nodes) != 1:
        return TemporalGraphValidationIssue(
            "source_count", "Temporal graph requires exactly one Frame Stream Input."
        )
    return None


PROVIDER_NODE_TYPES = {
    "temporal_motion_detector": TemporalPortKind.OBSERVATION_SERIES,
    "temporal_stabilizer": TemporalPortKind.OBSERVATION_SERIES,
    "temporal_tracker": TemporalPortKind.TRACK_SERIES,
}


def _provider_role_issue(node, descriptor):
    role = node.authoring_node_type
    if role not in PROVIDER_NODE_TYPES:
        return None  # Raw temporal processors do not promise an editor role.
    outputs = dict(descriptor.capability.graph_outputs)
    if role in outputs and node.output_kind is PROVIDER_NODE_TYPES[role]:
        return None
    return TemporalGraphValidationIssue(
        "provider_role_mismatch",
        f"Provider {node.provider_id!r} cannot supply {role!r} ({node.output_kind.value}). "
        f"Choose another provider or a supported role: {sorted(outputs)}. "
        f"Actual outputs: {descriptor.output_kinds}.",
        node.node_id,
    )


def validate_temporal_graph(
    spec: TemporalGraphSpec,
    provider_registry,
    *,
    scope: str,
) -> tuple[TemporalGraphValidationIssue, ...]:
    issues: list[TemporalGraphValidationIssue] = []
    nodes = {node.node_id: node for node in spec.nodes}
    if len(nodes) != len(spec.nodes):
        issues.append(TemporalGraphValidationIssue("duplicate_node_id", "Temporal graph node ids must be unique."))
    if issue := _source_count_issue(spec):
        issues.append(issue)
    descriptors = {item.provider_id: item for item in provider_registry.descriptors()}
    for node in spec.nodes:
        if node.node_type == "frame_stream_input":
            if node.output_kind is not TemporalPortKind.FRAME_STREAM:
                issues.append(TemporalGraphValidationIssue("source_port_kind", "Frame Stream Input must emit frame_stream.", node.node_id))
            continue
        descriptor = descriptors.get(node.provider_id)
        if descriptor is None:
            issues.append(TemporalGraphValidationIssue("provider_missing", f"Temporal provider is not registered: {node.provider_id}", node.node_id))
        elif issue := _provider_role_issue(node, descriptor):
            issues.append(issue)
        elif not descriptor.available:
            issues.append(TemporalGraphValidationIssue("provider_unavailable", descriptor.unavailable_reason or "Temporal provider is unavailable.", node.node_id))
        if scope == "live" and (
            not node.supports_live
            or node.future_frames > 0
            or (descriptor is not None and not descriptor.supports_live)
        ):
            issues.append(TemporalGraphValidationIssue("live_future_unsupported", "Live temporal nodes cannot require future frames.", node.node_id))
        if node.input_kind is not TemporalPortKind.FRAME_STREAM:
            issues.append(TemporalGraphValidationIssue("processor_input_kind", "Executable temporal providers currently require frame_stream input.", node.node_id))
    for edge in spec.edges:
        source = nodes.get(edge.source_node_id)
        target = nodes.get(edge.target_node_id)
        if source is None or target is None:
            issues.append(TemporalGraphValidationIssue("edge_node_missing", "Temporal edge references an unknown node."))
            continue
        if source.output_kind is not edge.kind or target.input_kind is not edge.kind:
            issues.append(TemporalGraphValidationIssue("edge_kind_mismatch", f"Temporal edge kind {edge.kind.value} does not match its ports."))
    incoming: dict[str, list[TemporalGraphEdge]] = {node_id: [] for node_id in nodes}
    for edge in spec.edges:
        if edge.target_node_id in incoming:
            incoming[edge.target_node_id].append(edge)
    for node in spec.nodes:
        if node.node_type == "frame_stream_input":
            if incoming.get(node.node_id):
                issues.append(
                    TemporalGraphValidationIssue(
                        "source_has_input", "Frame Stream Input cannot have incoming edges.", node.node_id
                    )
                )
            continue
        node_inputs = incoming.get(node.node_id, ())
        if len(node_inputs) != 1:
            issues.append(
                TemporalGraphValidationIssue(
                    "processor_input_count",
                    "Executable temporal provider nodes require exactly one incoming stream edge.",
                    node.node_id,
                )
            )
    return tuple(issues)


def resolve_temporal_graph_output_contract(
    spec: TemporalGraphSpec,
    provider_registry,
) -> tuple[tuple[str, ...], tuple[TemporalOutputSchema, ...]]:
    """Resolve the graph's emitted kinds and schemas from provider owners."""

    descriptors = {
        item.provider_id: item
        for item in provider_registry.descriptors()
    }
    output_kinds: list[str] = []
    schemas_by_kind: dict[str, TemporalOutputSchema] = {}
    for node in spec.nodes:
        if node.node_type == "frame_stream_input":
            continue
        descriptor = descriptors.get(node.provider_id)
        if descriptor is None:
            raise LookupError(
                "Temporal graph provider is not registered: "
                f"{node.provider_id}"
            )
        if not descriptor.available:
            raise ValueError(
                "Temporal graph provider is unavailable: "
                f"{node.provider_id}: "
                f"{descriptor.unavailable_reason or 'no reason reported'}"
            )
        if issue := _provider_role_issue(node, descriptor):
            raise ValueError(issue.message)
        for output_kind in descriptor.output_kinds:
            if output_kind not in output_kinds:
                output_kinds.append(output_kind)
        for schema in descriptor.output_schemas:
            current = schemas_by_kind.get(schema.output_kind)
            if current is not None and current != schema:
                raise ValueError(
                    "Temporal graph output schema conflict for "
                    f"{schema.output_kind!r}."
                )
            schemas_by_kind.setdefault(schema.output_kind, schema)
    return (
        tuple(output_kinds),
        tuple(
            schemas_by_kind[output_kind]
            for output_kind in output_kinds
            if output_kind in schemas_by_kind
        ),
    )


def temporal_graph_from_method_flow(spec) -> TemporalGraphSpec:
    """Compile the supported method-editor subset into the core temporal graph.

    Unsupported visual nodes fail explicitly; no node or edge is dropped.
    """
    from ..pipeline.method_graph_ui.models import graph_node_is_active_for_spec

    family = str(getattr(spec, "execution_family", "frame") or "frame")
    if family != "temporal":
        raise ValueError("Method-flow graph execution_family must be 'temporal'.")
    from ..providers.composition import build_temporal_provider_registry

    providers = build_temporal_provider_registry(spec.cv_mode)
    descriptors = {entry.provider_id: entry for entry in providers.descriptors()}
    nodes = []
    nodes_by_id = {}
    disabled_node_ids = set()
    for node in spec.nodes:
        if not graph_node_is_active_for_spec(spec, node):
            disabled_node_ids.add(str(node.id))
            continue
        node_type = str(getattr(node, "node_type", "") or "")
        if node_type == "source_frame_stream":
            compiled = TemporalGraphNode(
                str(node.id), "frame_stream_input",
                output_kind=TemporalPortKind.FRAME_STREAM,
                authoring_node_type=node_type,
            )
        elif node_type in PROVIDER_NODE_TYPES:
            params = dict(node.params)
            provider_id = str(params.pop("provider_id", "") or "").strip()
            history = params.pop("history_frames", 0)
            future = params.pop("future_frames", 0)
            if type(history) is not int or type(future) is not int:
                raise ValueError(f"Temporal node {node.id!r} requires integer frame counts.")
            if not provider_id:
                raise ValueError(f"Temporal node {node.id!r} has no explicit provider_id.")
            compiled = TemporalGraphNode(
                str(node.id), "temporal_processor", provider_id, params,
                input_kind=TemporalPortKind.FRAME_STREAM,
                output_kind=PROVIDER_NODE_TYPES[node_type],
                history_frames=history, future_frames=future,
                authoring_node_type=node_type,
            )
            descriptor = descriptors.get(provider_id)
            if descriptor is None:
                raise ValueError(f"Temporal provider is not registered in this mode: {provider_id}")
            if issue := _provider_role_issue(compiled, descriptor):
                raise ValueError(f"{issue.code}: {issue.message}")
        else:
            raise ValueError(
                f"Temporal method-flow node is not executable yet: {node_type!r} ({node.id})."
            )
        nodes.append(compiled)
        nodes_by_id[str(node.id)] = compiled
    edges = []
    for edge in tuple(getattr(spec, "edges", ()) or ()):
        if not bool(getattr(edge, "enabled", True)):
            continue
        source = nodes_by_id.get(str(edge.source_node_id))
        target = nodes_by_id.get(str(edge.target_node_id))
        if source is None or target is None:
            if (
                str(edge.source_node_id) in disabled_node_ids
                or str(edge.target_node_id) in disabled_node_ids
            ):
                # An edge incident to a disabled node is disabled transitively.
                continue
            raise ValueError(
                f"Temporal method-flow edge {edge.id!r} references an "
                "unknown or unsupported node."
            )
        if (
            source.output_kind is not TemporalPortKind.FRAME_STREAM
            or target.input_kind is not TemporalPortKind.FRAME_STREAM
            or edge.source_port_key != "frames"
            or edge.target_port_key != "frames"
        ):
            raise ValueError(
                f"Temporal method-flow edge {edge.id!r} is not a supported frame_stream edge. "
                "Connect the stream source's frames output to a processor's frames input."
            )
        edges.append(
            TemporalGraphEdge(
                str(edge.source_node_id),
                str(edge.target_node_id),
                TemporalPortKind.FRAME_STREAM,
                edge_id=str(edge.id or ""),
            )
        )
    graph_id = str(dict(getattr(spec, "metadata", {}) or {}).get("graph_id") or "method_flow")
    graph = TemporalGraphSpec(graph_id, tuple(nodes), tuple(edges))
    if issue := _source_count_issue(graph):
        raise ValueError(issue.message)
    return graph


class TemporalGraphProcessor:
    temporal_capability = TemporalExecutionCapability.STATEFUL_SEQUENCE

    def __init__(
        self,
        spec: TemporalGraphSpec,
        provider_registry,
        *,
        scope: str = "offline_range",
        processor_id: str = "",
    ) -> None:
        issues = validate_temporal_graph(spec, provider_registry, scope=scope)
        if issues:
            detail = "; ".join(f"{item.code}: {item.message}" for item in issues)
            raise ValueError(f"Temporal graph validation failed: {detail}")
        self.spec = spec
        self.processor_id = (
            str(processor_id or "").strip()
            or f"temporal_graph:{spec.graph_id}"
        )
        self._processors = tuple(
            (node, provider_registry.create(node.provider_id))
            for node in spec.nodes if node.node_type != "frame_stream_input"
        )
        output_kinds, output_schemas = resolve_temporal_graph_output_contract(
            spec,
            provider_registry,
        )
        compiled_nodes = []
        for node, processor in self._processors:
            normalizer = getattr(processor, "normalize_params", None)
            params = (
                dict(normalizer(dict(node.params)))
                if callable(normalizer)
                else dict(node.params)
            )
            compiled_nodes.append(
                {
                    "node_id": node.node_id,
                    "provider_id": processor.processor_id,
                    "params": params,
                    "input_kind": node.input_kind.value if node.input_kind else None,
                    "output_kind": node.output_kind.value,
                    "provenance": dict(getattr(processor, "execution_provenance", {}) or {}),
                }
            )
        self.execution_provenance = {
            "method_id": "temporal_graph",
            "algorithm_id": spec.graph_id,
            "implementation_id": "screph.cv.temporal.graph",
            "implementation_version": "2",
            "runtime_id": "screph.cv.temporal.sequential.v1",
            "target": "cpu",
            "graph_nodes": compiled_nodes,
            "compiled_graph": temporal_graph_plan_payload(spec),
            "compiled_graph_digest": temporal_graph_plan_digest(spec),
            "output_kinds": list(output_kinds),
            "output_schemas": [
                schema.to_dict()
                for schema in output_schemas
            ],
        }
        self._open = False

    def prepare_execution(self, run_spec) -> None:
        from dataclasses import replace
        compiled_nodes = []
        by_id = {item["node_id"]: item for item in self.execution_provenance["graph_nodes"]}
        for node, processor in self._processors:
            prepare = getattr(processor, "prepare_execution", None)
            if callable(prepare):
                prepare(replace(run_spec, processor_id=processor.processor_id,
                                params={**dict(run_spec.params), **dict(node.params)}))
            compiled_nodes.append({**by_id[node.node_id],
                "provenance": dict(getattr(processor, "execution_provenance", {}) or {})})
        self.execution_provenance = {**self.execution_provenance, "graph_nodes": compiled_nodes}

    def bind_artifact_writer(self, writer) -> None:
        for _node, processor in self._processors:
            bind = getattr(processor, "bind_artifact_writer", None)
            if callable(bind):
                bind(writer)

    def request_stop(self, reason="cancelled") -> None:
        for _node, processor in self._processors:
            stop = getattr(processor, "request_stop", None)
            if callable(stop):
                stop(reason)

    @property
    def execution_receipt(self):
        return {node.node_id: dict(processor.execution_receipt)
                for node, processor in self._processors if getattr(processor, "execution_receipt", None)}

    def open(self, context: TemporalExecutionContext) -> None:
        if self._open:
            raise RuntimeError("Temporal graph processor is already open.")
        opened = []
        try:
            for node, processor in self._processors:
                merged = {**dict(context.params), **dict(node.params)}
                opened.append(processor)
                processor.open(TemporalExecutionContext(context.run_id, merged))
        except Exception as error:
            cleanup_errors = []
            for processor in reversed(opened):
                try:
                    processor.close("open_failed")
                except Exception as cleanup:
                    cleanup_errors.append(f"{processor.processor_id}: {cleanup}")
            if cleanup_errors:
                raise RuntimeError(f"{error}; cleanup: {'; '.join(cleanup_errors)}") from error
            raise
        self._open = True

    def process(self, packet: DecodedFramePacket) -> tuple[TemporalObservation, ...]:
        if not self._open:
            raise RuntimeError("Temporal graph processor is not open.")
        observations = []
        for node, processor in self._processors:
            started = perf_counter()
            produced = processor.process(packet)
            latency_ms = (perf_counter() - started) * 1000.0
            for item in produced if isinstance(produced, tuple) else (produced,):
                observations.append(
                    TemporalObservation(
                        item.sequence_number, item.source_frame_ref, item.output_kind,
                        {**dict(item.payload), "temporal_node_id": node.node_id, "node_latency_ms": latency_ms},
                        item.empty,
                    )
                )
        return tuple(observations)

    def flush(self):
        for node, processor in self._processors:
            flush = getattr(processor, "flush", None)
            if not callable(flush):
                raise TypeError(f"Temporal provider {processor.processor_id!r} does not implement flush().")
            started = perf_counter()
            produced = iter(flush() or ())
            try:
                for item in produced:
                    yield TemporalObservation(
                        item.sequence_number,
                        item.source_frame_ref,
                        item.output_kind,
                        {
                            **dict(item.payload),
                            "temporal_node_id": node.node_id,
                            "node_latency_ms": (perf_counter() - started) * 1000.0,
                            "lifecycle_phase": "flush",
                        },
                        item.empty,
                    )
            finally:
                close = getattr(produced, "close", None)
                if callable(close):
                    close()

    def reset(self, reason: str) -> None:
        for _node, processor in self._processors:
            processor.reset(reason)

    def close(self, reason: str) -> None:
        errors = []
        for _node, processor in reversed(self._processors):
            try:
                processor.close(reason)
            except Exception as exc:
                errors.append(f"{processor.processor_id}: {type(exc).__name__}: {exc}")
        self._open = False
        if errors:
            raise RuntimeError("; ".join(errors))


__all__ = [
    "TemporalGraphEdge", "TemporalGraphNode", "TemporalGraphProcessor",
    "TemporalGraphSpec", "TemporalGraphValidationIssue", "TemporalPortKind",
    "temporal_graph_plan_digest", "temporal_graph_plan_payload",
    "validate_temporal_graph",
    "temporal_graph_from_method_flow",
]
