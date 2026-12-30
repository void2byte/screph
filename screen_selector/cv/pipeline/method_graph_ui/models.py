from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import hashlib
import json
import logging
from typing import Any, Dict, Iterable, List, Optional, Tuple
import uuid

from ...app_mode import AppMode, parse_app_mode
from ..spec_migration import (
    CVSpecDecodeResult,
    build_migration_report,
    reject_unknown_fields,
    require_supported_schema_version,
)
from ..spec_identity import (
    CVSpecKind,
    CVSpecRevision,
    deterministic_legacy_spec_id,
    new_spec_id,
    parse_spec_kind,
    parse_spec_revision,
)

logger = logging.getLogger(__name__)


UNIQUE_NODE_TYPES = frozenset({"source_image", "source_point_prompt", "source_frame_stream", "result_output"})


GRAPH_NODE_LAYOUT_METADATA_KEY = "layout"
GRAPH_NODE_LAYOUT_SIZE_KEY = "size"


class GraphNodeRole(str, Enum):
    SOURCE = "source"
    METHOD = "method"
    CONTROL = "control"
    UTILITY = "utility"
    SINK = "sink"


@dataclass(frozen=True)
class GraphPortSpec:
    key: str
    kind: str
    label: str = ""
    optional: bool = False
    multi_input: bool = False
    description: str = ""


@dataclass
class GraphNodeSpec:
    id: str
    node_type: str
    title: str
    role: GraphNodeRole | str = GraphNodeRole.METHOD
    enabled: bool = True
    params: Dict[str, Any] = field(default_factory=dict)
    inputs: Tuple[GraphPortSpec, ...] = ()
    outputs: Tuple[GraphPortSpec, ...] = ()
    position: Tuple[float, float] = (0.0, 0.0)
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class GraphEdgeSpec:
    id: str
    source_node_id: str
    source_port_key: str
    target_node_id: str
    target_port_key: str
    enabled: bool = True
    metadata: Dict[str, Any] = field(default_factory=dict)
    input_order: int = 0


def graph_edge_order_key(edge: GraphEdgeSpec) -> tuple[str, str, int]:
    return edge.target_node_id, edge.target_port_key, edge.input_order


def graph_edge_order_errors(edges: Iterable[GraphEdgeSpec]) -> list[str]:
    """Positions belong to the destination port, including inactive wires."""
    seen = set()
    errors = []
    for edge in edges:
        key = graph_edge_order_key(edge)
        if type(edge.input_order) is not int or edge.input_order < 0:
            errors.append(f'Edge "{edge.id}" requires a non-negative integer input_order.')
        elif key in seen:
            errors.append(
                f'Duplicate input_order {edge.input_order} on "{edge.target_node_id}.{edge.target_port_key}".'
            )
        else:
            seen.add(key)
    return errors


@dataclass(frozen=True)
class GraphOutputBinding:
    result_node_id: str = ""
    preview_node_id: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "result_node_id",
            str(self.result_node_id or "").strip(),
        )
        object.__setattr__(
            self,
            "preview_node_id",
            str(self.preview_node_id or "").strip(),
        )


@dataclass
class GraphSpec:
    version: int = 1
    nodes: List[GraphNodeSpec] = field(default_factory=list)
    edges: List[GraphEdgeSpec] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)
    cv_mode: AppMode | str | None = None
    execution_family: str = ""
    output_binding: GraphOutputBinding | Dict[str, Any] | None = None
    spec_id: str = field(
        default_factory=lambda: new_spec_id(CVSpecKind.METHOD_GRAPH)
    )
    spec_kind: CVSpecKind | str = CVSpecKind.METHOD_GRAPH
    revision: CVSpecRevision | Dict[str, Any] = field(
        default_factory=CVSpecRevision
    )

    def __post_init__(self) -> None:
        metadata = dict(self.metadata or {})
        legacy_cv_mode = metadata.pop("cv_mode", None)
        legacy_family = metadata.pop("execution_family", None)
        self.cv_mode = parse_app_mode(
            self.cv_mode
            if self.cv_mode not in (None, "")
            else legacy_cv_mode
            if legacy_cv_mode not in (None, "")
            else AppMode.GENERAL
        )
        self.execution_family = _parse_execution_family(
            self.execution_family or legacy_family or "frame"
        )
        self.output_binding = _parse_graph_output_binding(
            self.output_binding,
            allow_none=True,
        )
        if not isinstance(self.spec_id, str):
            raise ValueError("Graph spec_id must be a string.")
        self.spec_id = self.spec_id.strip()
        if not self.spec_id:
            raise ValueError("Graph spec_id must not be empty.")
        self.spec_kind = parse_spec_kind(
            self.spec_kind,
            expected=CVSpecKind.METHOD_GRAPH,
        )
        self.revision = parse_spec_revision(self.revision)
        self.metadata = metadata


GRAPH_SCHEMA_VERSION = "0.4.0"
GRAPH_LEGACY_SCHEMA_VERSIONS = ("0.1.0", "0.2.0")
GRAPH_LEGACY_FORMAT_VERSIONS = ("1", "2")
PRODUCER = "Screph"
GRAPH_JSON_ROLE = "cv_pipeline_graph"
_GRAPH_ROOT_FIELDS = frozenset(
    {
        "json_role",
        "version",
        "schema_version_semver",
        "producer",
        "spec_id",
        "spec_kind",
        "revision",
        "cv_mode",
        "execution_family",
        "output_binding",
        "nodes",
        "edges",
        "metadata",
        "validation_errors",
    }
)
_SPEC_REVISION_FIELDS = frozenset({"semantic", "layout"})
_GRAPH_NON_SEMANTIC_ROOT_METADATA_FIELDS = frozenset(
    {
        "comment_frames",
        "catalog_binding",
        "fixture_id",
        "legacy_fields_removed",
        "migration_warnings",
        "native_recipe",
        "origin",
        "schema_version_from",
        "schema_version_to",
        "task_catalog",
        "validation_errors",
    }
)
_GRAPH_OUTPUT_BINDING_FIELDS = frozenset(
    {
        "result_node_id",
        "preview_node_id",
    }
)
_GRAPH_NODE_FIELDS = frozenset(
    {
        "id",
        "node_type",
        "title",
        "role",
        "enabled",
        "params",
        "inputs",
        "outputs",
        "position",
        "metadata",
    }
)
_GRAPH_EDGE_FIELDS = frozenset(
    {
        "id",
        "source_node_id",
        "source_port_key",
        "target_node_id",
        "target_port_key",
        "input_order",
        "enabled",
        "metadata",
    }
)
_GRAPH_PORT_FIELDS = frozenset(
    {
        "key",
        "kind",
        "label",
        "optional",
        "multi_input",
        "description",
    }
)


class GraphSpecDecodeError(ValueError):
    """Raised by strict method-flow graph readers for malformed payloads."""


def _schema_version_from_payload(data: Any, fallback: str = "legacy") -> str:
    if isinstance(data, dict):
        for key in ("schema_version_semver", "schema_version", "version"):
            value = data.get(key)
            if value not in ("", None):
                return str(value)
    return fallback


def _ensure_migration_metadata(
    metadata: Dict[str, Any],
    *,
    schema_version_from: str = "",
) -> Dict[str, Any]:
    out = dict(metadata or {})
    out.setdefault("schema_version_from", str(schema_version_from or "legacy"))
    out.setdefault("schema_version_to", GRAPH_SCHEMA_VERSION)
    out.setdefault("migration_warnings", [])
    out.setdefault("legacy_fields_removed", [])
    return out


def _append_migration_warning(
    metadata: Dict[str, Any],
    *,
    schema_version_from: str = "",
    message: str,
    **context: Any,
) -> Dict[str, Any]:
    out = _ensure_migration_metadata(
        metadata,
        schema_version_from=schema_version_from,
    )
    out["migration_warnings"] = [
        *list(out.get("migration_warnings") or []),
        {
            "message": str(message or ""),
            **{
                key: value
                for key, value in context.items()
                if value not in ("", None)
            },
        },
    ]
    return out


def _prune_empty_migration_metadata(metadata: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(metadata or {})
    if not out.get("migration_warnings") and not out.get("legacy_fields_removed"):
        out.pop("schema_version_from", None)
        out.pop("schema_version_to", None)
        out.pop("migration_warnings", None)
        out.pop("legacy_fields_removed", None)
    return out


def _read_payload_metadata(
    data: Dict[str, Any],
    *,
    strict: bool,
    schema_version_from: str,
) -> Dict[str, Any]:
    raw_metadata = data.get("metadata")
    if raw_metadata in (None, ""):
        return {}
    if isinstance(raw_metadata, dict):
        return dict(raw_metadata)
    if strict:
        raise GraphSpecDecodeError("Graph spec metadata must be an object.")
    return _append_migration_warning(
        {},
        schema_version_from=schema_version_from,
        message="metadata_not_object",
        metadata_type=type(raw_metadata).__name__,
    )


def _normalize_kind(kind: Any) -> str:
    return str(getattr(kind, "value", kind) or "").strip()


def new_graph_node(
    node_type: str,
    title: str,
    *,
    role: GraphNodeRole | str = GraphNodeRole.METHOD,
    enabled: bool = True,
    params: Optional[Dict[str, Any]] = None,
    inputs: Iterable[GraphPortSpec] = (),
    outputs: Iterable[GraphPortSpec] = (),
    position: Tuple[float, float] = (0.0, 0.0),
    metadata: Optional[Dict[str, Any]] = None,
    node_id: Optional[str] = None,
) -> GraphNodeSpec:
    return GraphNodeSpec(
        id=str(node_id or uuid.uuid4()),
        node_type=str(node_type or "").strip(),
        title=str(title or node_type or "").strip(),
        role=role,
        enabled=bool(enabled),
        params=dict(params or {}),
        inputs=tuple(inputs or ()),
        outputs=tuple(outputs or ()),
        position=(float(position[0]), float(position[1])),
        metadata=dict(metadata or {}),
    )


def new_graph_edge(
    source_node_id: str,
    source_port_key: str,
    target_node_id: str,
    target_port_key: str,
    *,
    enabled: bool = True,
    metadata: Optional[Dict[str, Any]] = None,
    edge_id: Optional[str] = None,
    input_order: int = 0,
) -> GraphEdgeSpec:
    return GraphEdgeSpec(
        id=str(edge_id or uuid.uuid4()),
        source_node_id=str(source_node_id or "").strip(),
        source_port_key=str(source_port_key or "").strip(),
        target_node_id=str(target_node_id or "").strip(),
        target_port_key=str(target_port_key or "").strip(),
        input_order=input_order,
        enabled=bool(enabled),
        metadata=dict(metadata or {}),
    )


def get_graph_node_layout_size(node: GraphNodeSpec) -> tuple[float, float] | None:
    metadata = dict(getattr(node, "metadata", {}) or {})
    layout = metadata.get(GRAPH_NODE_LAYOUT_METADATA_KEY)
    if not isinstance(layout, dict):
        return None
    raw_size = layout.get(GRAPH_NODE_LAYOUT_SIZE_KEY)
    if not isinstance(raw_size, (list, tuple)) or len(raw_size) < 2:
        return None
    try:
        width = max(float(raw_size[0]), 1.0)
        height = max(float(raw_size[1]), 1.0)
    except Exception as exc:
        logger.debug("Method-flow models: failed to read node layout size node_id=%s", str(getattr(node, "id", "") or ""), exc_info=exc)
        return None
    return width, height


def set_graph_node_layout_size(node: GraphNodeSpec, size: tuple[float, float] | None) -> None:
    metadata = dict(getattr(node, "metadata", {}) or {})
    layout = dict(metadata.get(GRAPH_NODE_LAYOUT_METADATA_KEY) or {})
    if size is None:
        layout.pop(GRAPH_NODE_LAYOUT_SIZE_KEY, None)
    else:
        try:
            width = max(float(size[0]), 1.0)
            height = max(float(size[1]), 1.0)
        except Exception as exc:
            logger.debug("Method-flow models: failed to set node layout size node_id=%s", str(getattr(node, "id", "") or ""), exc_info=exc)
            return
        layout[GRAPH_NODE_LAYOUT_SIZE_KEY] = [width, height]
    if layout:
        metadata[GRAPH_NODE_LAYOUT_METADATA_KEY] = layout
    else:
        metadata.pop(GRAPH_NODE_LAYOUT_METADATA_KEY, None)
    node.metadata = metadata


def serialize_graph_port(port: GraphPortSpec) -> Dict[str, Any]:
    return {
        "key": str(port.key or "").strip(),
        "kind": _normalize_kind(port.kind),
        "label": str(port.label or ""),
        "optional": bool(port.optional),
        "multi_input": bool(port.multi_input),
        "description": str(port.description or ""),
    }


def deserialize_graph_port(data: Any) -> Optional[GraphPortSpec]:
    if not isinstance(data, dict):
        return None
    key = str(data.get("key") or "").strip()
    kind = _normalize_kind(data.get("kind"))
    if not key or not kind:
        return None
    return GraphPortSpec(
        key=key,
        kind=kind,
        label=str(data.get("label") or ""),
        optional=bool(data.get("optional", False)),
        multi_input=bool(data.get("multi_input", False)),
        description=str(data.get("description") or ""),
    )


def serialize_graph_node(node: GraphNodeSpec) -> Dict[str, Any]:
    return {
        "id": str(node.id or ""),
        "node_type": str(node.node_type or ""),
        "title": str(node.title or ""),
        "role": str(getattr(node.role, "value", node.role) or ""),
        "enabled": bool(node.enabled),
        "params": dict(node.params or {}),
        "inputs": [serialize_graph_port(port) for port in (node.inputs or ())],
        "outputs": [serialize_graph_port(port) for port in (node.outputs or ())],
        "position": [float(node.position[0]), float(node.position[1])],
        "metadata": dict(node.metadata or {}),
    }


def deserialize_graph_node(data: Any) -> Optional[GraphNodeSpec]:
    if not isinstance(data, dict):
        return None
    node_type = str(data.get("node_type") or "").strip()
    if not node_type:
        return None
    role_raw = str(data.get("role") or GraphNodeRole.METHOD.value).strip()
    try:
        role: GraphNodeRole | str = GraphNodeRole(role_raw)
    except Exception as exc:
        logger.debug("Method-flow models: unknown node role %s; keeping raw value", role_raw, exc_info=exc)
        role = role_raw or GraphNodeRole.METHOD
    raw_position = data.get("position", [0.0, 0.0])
    x = 0.0
    y = 0.0
    if isinstance(raw_position, (list, tuple)) and len(raw_position) >= 2:
        try:
            x = float(raw_position[0])
            y = float(raw_position[1])
        except Exception as exc:
            logger.debug("Method-flow models: failed to normalize node position node_type=%s", node_type, exc_info=exc)
            x = 0.0
            y = 0.0
    ports_in = tuple(
        port
        for port in (deserialize_graph_port(item) for item in (data.get("inputs") or []))
        if port is not None
    )
    ports_out = tuple(
        port
        for port in (deserialize_graph_port(item) for item in (data.get("outputs") or []))
        if port is not None
    )
    return GraphNodeSpec(
        id=str(data.get("id") or "legacy-node"),
        node_type=node_type,
        title=str(data.get("title") or node_type),
        role=role,
        enabled=bool(data.get("enabled", True)),
        params=dict(data.get("params", {}) or {}),
        inputs=ports_in,
        outputs=ports_out,
        position=(x, y),
        metadata=dict(data.get("metadata", {}) or {}),
    )


def serialize_graph_edge(edge: GraphEdgeSpec) -> Dict[str, Any]:
    return {
        "id": str(edge.id or ""),
        "source_node_id": str(edge.source_node_id or ""),
        "source_port_key": str(edge.source_port_key or ""),
        "target_node_id": str(edge.target_node_id or ""),
        "target_port_key": str(edge.target_port_key or ""),
        "input_order": edge.input_order,
        "enabled": bool(edge.enabled),
        "metadata": dict(edge.metadata or {}),
    }


def deserialize_graph_edge(data: Any) -> Optional[GraphEdgeSpec]:
    if not isinstance(data, dict):
        return None
    source_node_id = str(data.get("source_node_id") or "").strip()
    target_node_id = str(data.get("target_node_id") or "").strip()
    source_port_key = str(data.get("source_port_key") or "").strip()
    target_port_key = str(data.get("target_port_key") or "").strip()
    if not source_node_id or not target_node_id or not source_port_key or not target_port_key:
        return None
    order = data.get("input_order")
    if type(order) is not int or order < 0:
        return None
    return GraphEdgeSpec(
        id=str(data.get("id") or "legacy-edge"),
        source_node_id=source_node_id,
        source_port_key=source_port_key,
        target_node_id=target_node_id,
        target_port_key=target_port_key,
        input_order=order,
        enabled=bool(data.get("enabled", True)),
        metadata=dict(data.get("metadata", {}) or {}),
    )


def serialize_graph_spec(spec: GraphSpec) -> Dict[str, Any]:
    metadata = _prune_empty_migration_metadata(
        {
            key: value
            for key, value in dict(getattr(spec, "metadata", {}) or {}).items()
            if key not in {"cv_mode", "execution_family"}
        }
    )
    output_binding = resolve_graph_output_binding(spec)
    return {
        "json_role": GRAPH_JSON_ROLE,
        "version": int(getattr(spec, "version", 1) or 1),
        "schema_version_semver": GRAPH_SCHEMA_VERSION,
        "producer": PRODUCER,
        "spec_id": spec.spec_id,
        "spec_kind": spec.spec_kind.value,
        "revision": spec.revision.to_dict(),
        "cv_mode": parse_app_mode(spec.cv_mode).value,
        "execution_family": _parse_execution_family(spec.execution_family),
        "output_binding": {
            "result_node_id": output_binding.result_node_id,
            "preview_node_id": output_binding.preview_node_id,
        },
        "nodes": [
            serialize_graph_node(node)
            for node in sorted(
                (spec.nodes or []),
                key=lambda item: str(item.id or ""),
            )
        ],
        "edges": [
            serialize_graph_edge(edge)
            for edge in sorted(spec.edges, key=graph_edge_order_key)
        ],
        "metadata": metadata,
        "validation_errors": list(metadata.get("validation_errors", []) or []),
    }


def graph_spec_semantic_payload(spec: GraphSpec) -> Dict[str, Any]:
    """Return execution semantics independent of identity, revision and layout."""
    from .composition_projection import semantic_node_params

    binding = resolve_graph_output_binding(spec)
    nodes = []
    for node in tuple(spec.nodes or ()):
        node_metadata = {
            str(key): value
            for key, value in dict(node.metadata or {}).items()
            if str(key) not in {GRAPH_NODE_LAYOUT_METADATA_KEY, "locked"}
        }
        nodes.append(
            {
                "id": str(node.id or ""),
                "node_type": str(node.node_type or ""),
                "role": str(getattr(node.role, "value", node.role) or ""),
                "enabled": bool(node.enabled),
                "params": semantic_node_params(node.node_type, node.params),
                "inputs": sorted(
                    (
                        serialize_graph_port(port)
                        for port in tuple(node.inputs or ())
                    ),
                    key=_stable_projection_sort_key,
                ),
                "outputs": sorted(
                    (
                        serialize_graph_port(port)
                        for port in tuple(node.outputs or ())
                    ),
                    key=_stable_projection_sort_key,
                ),
                "metadata": node_metadata,
            }
        )
    edges = [
        serialize_graph_edge(edge)
        for edge in tuple(spec.edges or ())
    ]
    root_metadata = {
        str(key): value
        for key, value in dict(spec.metadata or {}).items()
        if str(key) not in _GRAPH_NON_SEMANTIC_ROOT_METADATA_FIELDS
    }
    return {
        "spec_kind": CVSpecKind.METHOD_GRAPH.value,
        "cv_mode": parse_app_mode(spec.cv_mode).value,
        "execution_family": _parse_execution_family(spec.execution_family),
        "output_binding": {
            "result_node_id": binding.result_node_id,
            "preview_node_id": binding.preview_node_id,
        },
        "nodes": sorted(nodes, key=_stable_projection_sort_key),
        "edges": sorted(edges, key=_stable_projection_sort_key),
        "metadata": root_metadata,
    }


def graph_spec_layout_payload(spec: GraphSpec) -> Dict[str, Any]:
    """Return presentation-only authoring state."""
    from .composition_projection import definition_layout

    node_layout = []
    for node in tuple(spec.nodes or ()):
        metadata = dict(node.metadata or {})
        node_layout.append(
            {
                "id": str(node.id or ""),
                "title": str(node.title or ""),
                "position": [
                    float(node.position[0]),
                    float(node.position[1]),
                ],
                "layout": metadata.get(GRAPH_NODE_LAYOUT_METADATA_KEY),
                "locked": bool(metadata.get("locked")),
                "definition": definition_layout(node.params),
            }
        )
    return {
        "nodes": sorted(node_layout, key=_stable_projection_sort_key),
        "comment_frames": list(
            dict(spec.metadata or {}).get("comment_frames", []) or []
        ),
    }


def graph_spec_change_flags(
    before: GraphSpec,
    after: GraphSpec,
) -> tuple[bool, bool]:
    return (
        graph_spec_semantic_payload(before)
        != graph_spec_semantic_payload(after),
        graph_spec_layout_payload(before) != graph_spec_layout_payload(after),
    )


def advance_graph_spec_revision(
    before: GraphSpec,
    after: GraphSpec,
    *,
    base_revision: CVSpecRevision | None = None,
) -> tuple[bool, bool]:
    """Advance, never rewind, revision for one authored graph transition."""

    semantic_changed, layout_changed = graph_spec_change_flags(before, after)
    requested = base_revision or before.revision
    base = CVSpecRevision(
        semantic=max(
            before.revision.semantic,
            after.revision.semantic,
            requested.semantic,
        ),
        layout=max(
            before.revision.layout,
            after.revision.layout,
            requested.layout,
        ),
    )
    after.revision = base.bump(
        semantic=semantic_changed,
        layout=layout_changed,
    )
    return semantic_changed, layout_changed


def semantic_json_numbers(value):
    """Keep JSON number spelling out of graph identity across MCP clients."""
    if isinstance(value, float) and value.is_integer() and abs(value) < 2**53:
        return int(value)
    if isinstance(value, dict):
        return {key: semantic_json_numbers(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [semantic_json_numbers(item) for item in value]
    return value


def graph_spec_semantic_digest(spec: GraphSpec) -> str:
    normalized = json.dumps(
        semantic_json_numbers(graph_spec_semantic_payload(spec)),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def graph_node_execution_family(node: GraphNodeSpec) -> str:
    node_type = str(getattr(node, "node_type", "") or "").strip()
    if node_type == "source_frame_stream" or node_type.startswith("temporal_"):
        return "temporal"
    return "frame"


def graph_node_is_active_for_spec(
    spec: GraphSpec,
    node: GraphNodeSpec,
) -> bool:
    return (
        bool(getattr(node, "enabled", True))
        and graph_node_execution_family(node)
        == str(getattr(spec, "execution_family", "frame") or "frame")
    )


def _stable_projection_sort_key(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )


def current_graph_payload(data: Any) -> Any:
    """A graph saved as 0.3.0 in the current format; any other payload unchanged.

    0.4.0 only added ``input_order``. Until then the order of the saved wires was
    the order of a list input.
    """
    if (
        not isinstance(data, dict)
        or data.get("schema_version_semver") != "0.3.0"
        or not isinstance(data.get("edges"), list)
        or not all(isinstance(edge, dict) for edge in data["edges"])
    ):
        return data
    taken: Dict[tuple[str, str], int] = {}
    edges = []
    for edge in data["edges"]:
        port = str(edge.get("target_node_id")), str(edge.get("target_port_key"))
        edges.append({**edge, "input_order": taken.setdefault(port, 0)})
        taken[port] += 1
    edges.sort(key=lambda edge: (str(edge.get("target_node_id")), str(edge.get("target_port_key")),
                                 edge["input_order"]))
    return {**data, "schema_version_semver": GRAPH_SCHEMA_VERSION, "edges": edges}


def deserialize_graph_spec(data: Any) -> GraphSpec:
    return _deserialize_graph_spec(data, strict=False)


def deserialize_graph_spec_with_report(
    data: Any,
    *,
    strict: bool = False,
) -> CVSpecDecodeResult[GraphSpec]:
    data = current_graph_payload(data)
    spec = _deserialize_graph_spec(data, strict=strict)
    source_version = (
        require_supported_schema_version(
            data,
            current_version=GRAPH_SCHEMA_VERSION,
            strict=strict,
            error_type=GraphSpecDecodeError,
            spec_label="Graph spec",
            supported_legacy_versions=GRAPH_LEGACY_SCHEMA_VERSIONS,
            supported_legacy_format_versions=(
                GRAPH_LEGACY_FORMAT_VERSIONS
            ),
        )
        if isinstance(data, dict)
        else "invalid"
    )
    return CVSpecDecodeResult(
        spec=spec,
        migration_report=build_migration_report(
            spec_kind="method_graph",
            schema_version_from=source_version,
            schema_version_to=GRAPH_SCHEMA_VERSION,
            metadata=spec.metadata,
        ),
    )


def deserialize_graph_spec_strict(data: Any) -> GraphSpec:
    return _deserialize_graph_spec(data, strict=True)


def _deserialize_graph_spec(data: Any, *, strict: bool) -> GraphSpec:
    if not isinstance(data, dict):
        raise GraphSpecDecodeError("Graph spec payload must be an object.")
    data = current_graph_payload(data)
    json_role = str(data.get("json_role") or "").strip()
    if json_role and json_role != GRAPH_JSON_ROLE:
        raise GraphSpecDecodeError(
            f"Graph spec json_role must be {GRAPH_JSON_ROLE!r}."
        )
    if strict and not json_role:
        raise GraphSpecDecodeError(
            f"Graph spec json_role must be {GRAPH_JSON_ROLE!r}."
        )
    producer = str(data.get("producer") or "").strip()
    if producer and producer != PRODUCER:
        raise GraphSpecDecodeError(
            f"Graph spec producer must be {PRODUCER!r}."
        )
    source_version = require_supported_schema_version(
        data,
        current_version=GRAPH_SCHEMA_VERSION,
        strict=strict,
        error_type=GraphSpecDecodeError,
        spec_label="Graph spec",
        supported_legacy_versions=GRAPH_LEGACY_SCHEMA_VERSIONS,
        supported_legacy_format_versions=(
            GRAPH_LEGACY_FORMAT_VERSIONS
        ),
    )
    strict = strict or source_version == GRAPH_SCHEMA_VERSION
    if strict and not json_role:
        raise GraphSpecDecodeError(
            f"Graph spec json_role must be {GRAPH_JSON_ROLE!r}."
        )
    if strict and producer != PRODUCER:
        raise GraphSpecDecodeError(
            f"Graph spec producer must be {PRODUCER!r}."
        )
    if strict:
        reject_unknown_fields(
            data,
            allowed_fields=_GRAPH_ROOT_FIELDS,
            error_type=GraphSpecDecodeError,
            path="Graph spec",
        )
    schema_version_from = source_version
    metadata = _read_payload_metadata(
        data,
        strict=strict,
        schema_version_from=schema_version_from,
    )
    spec_id, spec_kind, revision, metadata = _read_graph_identity(
        data,
        strict=strict,
        metadata=metadata,
        schema_version_from=schema_version_from,
    )
    raw_cv_mode = data.get("cv_mode")
    if raw_cv_mode in (None, ""):
        raw_cv_mode = metadata.pop("cv_mode", None)
        if raw_cv_mode not in (None, ""):
            metadata = _append_migration_warning(
                metadata,
                schema_version_from=schema_version_from,
                message="legacy_metadata_cv_mode",
                migrated_cv_mode=str(raw_cv_mode),
            )
        elif strict:
            raise GraphSpecDecodeError("Graph spec cv_mode is required.")
        else:
            raw_cv_mode = AppMode.GENERAL.value
            metadata = _append_migration_warning(
                metadata,
                schema_version_from=schema_version_from,
                message="missing_cv_mode",
                assumed_cv_mode=raw_cv_mode,
            )
    else:
        metadata.pop("cv_mode", None)
    try:
        cv_mode = parse_app_mode(raw_cv_mode)
    except ValueError as exc:
        raise GraphSpecDecodeError(str(exc)) from exc

    raw_execution_family = data.get("execution_family")
    if raw_execution_family in (None, ""):
        raw_execution_family = metadata.pop("execution_family", None)
        if raw_execution_family not in (None, ""):
            metadata = _append_migration_warning(
                metadata,
                schema_version_from=schema_version_from,
                message="legacy_metadata_execution_family",
                migrated_execution_family=str(raw_execution_family),
            )
        elif strict:
            raise GraphSpecDecodeError(
                "Graph spec execution_family is required."
            )
        else:
            raw_execution_family = "frame"
            metadata = _append_migration_warning(
                metadata,
                schema_version_from=schema_version_from,
                message="missing_execution_family",
                assumed_execution_family=raw_execution_family,
            )
    else:
        metadata.pop("execution_family", None)
    try:
        execution_family = _parse_execution_family(raw_execution_family)
    except ValueError as exc:
        raise GraphSpecDecodeError(str(exc)) from exc

    raw_output_binding = data.get("output_binding")
    infer_output_binding = False
    output_binding_warning = ""
    if raw_output_binding in (None, ""):
        if strict:
            raise GraphSpecDecodeError(
                "Graph spec output_binding is required."
            )
        output_binding = None
        infer_output_binding = True
        output_binding_warning = "missing_output_binding"
    elif not isinstance(raw_output_binding, dict):
        if strict:
            raise GraphSpecDecodeError(
                "Graph spec output_binding must be an object."
            )
        output_binding = None
        infer_output_binding = True
        output_binding_warning = "output_binding_not_object"
    else:
        if strict:
            reject_unknown_fields(
                raw_output_binding,
                allowed_fields=_GRAPH_OUTPUT_BINDING_FIELDS,
                error_type=GraphSpecDecodeError,
                path="Graph spec output_binding",
            )
            missing_binding_fields = [
                field_name
                for field_name in _GRAPH_OUTPUT_BINDING_FIELDS
                if field_name not in raw_output_binding
            ]
            if missing_binding_fields:
                raise GraphSpecDecodeError(
                    "Graph spec output_binding is missing fields: "
                    + ", ".join(sorted(missing_binding_fields))
                    + "."
                )
            if not all(
                isinstance(raw_output_binding.get(field_name), str)
                for field_name in _GRAPH_OUTPUT_BINDING_FIELDS
            ):
                raise GraphSpecDecodeError(
                    "Graph spec output_binding fields must be strings."
                )
        try:
            output_binding = _parse_graph_output_binding(
                raw_output_binding,
                allow_none=False,
            )
        except ValueError as exc:
            raise GraphSpecDecodeError(str(exc)) from exc
    if not strict:
        if not json_role:
            metadata = _append_migration_warning(
                metadata,
                schema_version_from=schema_version_from,
                message="missing_json_role",
            )
        if not producer:
            metadata = _append_migration_warning(
                metadata,
                schema_version_from=schema_version_from,
                message="missing_producer",
                assumed_producer=PRODUCER,
            )
    try:
        version = int(data.get("version", 1) or 1)
    except Exception as exc:
        if strict:
            raise GraphSpecDecodeError("Graph spec version must be an integer.") from exc
        metadata = _append_migration_warning(
            metadata,
            schema_version_from=schema_version_from,
            message="invalid_version",
            version=str(data.get("version")),
        )
        logger.debug("Method-flow models: failed to normalize graph spec version", exc_info=exc)
        version = 1
    raw_nodes = data.get("nodes") or []
    raw_edges = data.get("edges") or []
    if not isinstance(raw_nodes, list):
        if strict:
            raise GraphSpecDecodeError("Graph spec nodes must be a list.")
        metadata = _append_migration_warning(
            metadata,
            schema_version_from=schema_version_from,
            message="nodes_not_list",
            nodes_type=type(raw_nodes).__name__,
        )
        raw_nodes = []
    if not isinstance(raw_edges, list):
        if strict:
            raise GraphSpecDecodeError("Graph spec edges must be a list.")
        metadata = _append_migration_warning(
            metadata,
            schema_version_from=schema_version_from,
            message="edges_not_list",
            edges_type=type(raw_edges).__name__,
        )
        raw_edges = []
    nodes: List[GraphNodeSpec] = []
    used_node_ids: set[str] = set()
    for index, item in enumerate(raw_nodes):
        prepared = _prepare_graph_node_payload(
            item,
            index=index,
            strict=strict,
            used_ids=used_node_ids,
            metadata=metadata,
            schema_version_from=schema_version_from,
        )
        metadata = prepared[1]
        node = deserialize_graph_node(prepared[0])
        if node is None:
            if strict:
                raise GraphSpecDecodeError(
                    f"Graph node at index {index} is malformed."
                )
            metadata = _append_migration_warning(
                metadata,
                schema_version_from=schema_version_from,
                message="malformed_node",
                collection="nodes",
                index=index,
            )
            continue
        nodes.append(node)
    edges: List[GraphEdgeSpec] = []
    used_edge_ids: set[str] = set()
    for index, item in enumerate(raw_edges):
        prepared = _prepare_graph_edge_payload(
            item,
            index=index,
            strict=strict,
            used_ids=used_edge_ids,
            metadata=metadata,
            schema_version_from=schema_version_from,
        )
        metadata = prepared[1]
        edge = deserialize_graph_edge(prepared[0])
        if edge is None:
            if strict:
                raise GraphSpecDecodeError(
                    f"Graph edge at index {index} is malformed."
                )
            metadata = _append_migration_warning(
                metadata,
                schema_version_from=schema_version_from,
                message="malformed_edge",
                collection="edges",
                index=index,
            )
            continue
        edges.append(edge)
    order_errors = graph_edge_order_errors(edges)
    if order_errors:
        raise GraphSpecDecodeError(" ".join(order_errors))
    if infer_output_binding:
        output_binding = _infer_graph_output_binding_from_nodes(nodes)
        metadata = _append_migration_warning(
            metadata,
            schema_version_from=schema_version_from,
            message=output_binding_warning,
            assigned_result_node_id=output_binding.result_node_id,
            assigned_preview_node_id=output_binding.preview_node_id,
        )
    return GraphSpec(
        version=version,
        nodes=nodes,
        edges=edges,
        metadata=_prune_empty_migration_metadata(metadata),
        cv_mode=cv_mode,
        execution_family=execution_family,
        output_binding=output_binding,
        spec_id=spec_id,
        spec_kind=spec_kind,
        revision=revision,
    )


def _read_graph_identity(
    data: Dict[str, Any],
    *,
    strict: bool,
    metadata: Dict[str, Any],
    schema_version_from: str,
) -> tuple[str, CVSpecKind, CVSpecRevision, Dict[str, Any]]:
    raw_spec_id = data.get("spec_id")
    if isinstance(raw_spec_id, str) and raw_spec_id.strip():
        spec_id = raw_spec_id.strip()
    elif strict:
        raise GraphSpecDecodeError(
            "Graph spec spec_id must be a non-empty string."
        )
    else:
        spec_id = deterministic_legacy_spec_id(
            data,
            kind=CVSpecKind.METHOD_GRAPH,
        )
        metadata = _append_migration_warning(
            metadata,
            schema_version_from=schema_version_from,
            message=(
                "missing_spec_id"
                if raw_spec_id in (None, "")
                else "invalid_spec_id"
            ),
            assigned_spec_id=spec_id,
        )

    raw_spec_kind = data.get("spec_kind")
    if raw_spec_kind in (None, ""):
        if strict:
            raise GraphSpecDecodeError("Graph spec spec_kind is required.")
        spec_kind = CVSpecKind.METHOD_GRAPH
        metadata = _append_migration_warning(
            metadata,
            schema_version_from=schema_version_from,
            message="missing_spec_kind",
            assumed_spec_kind=spec_kind.value,
        )
    else:
        try:
            spec_kind = parse_spec_kind(
                raw_spec_kind,
                expected=CVSpecKind.METHOD_GRAPH,
            )
        except ValueError as exc:
            raise GraphSpecDecodeError(str(exc)) from exc

    raw_revision = data.get("revision")
    if raw_revision is None:
        if strict:
            raise GraphSpecDecodeError("Graph spec revision is required.")
        revision = CVSpecRevision()
        metadata = _append_migration_warning(
            metadata,
            schema_version_from=schema_version_from,
            message="missing_revision",
            assumed_semantic_revision=0,
            assumed_layout_revision=0,
        )
    else:
        if strict:
            if not isinstance(raw_revision, dict):
                raise GraphSpecDecodeError(
                    "Graph spec revision must be an object."
                )
            reject_unknown_fields(
                raw_revision,
                allowed_fields=_SPEC_REVISION_FIELDS,
                error_type=GraphSpecDecodeError,
                path="Graph spec revision",
            )
            missing_revision_fields = sorted(
                _SPEC_REVISION_FIELDS.difference(raw_revision)
            )
            if missing_revision_fields:
                raise GraphSpecDecodeError(
                    "Graph spec revision is missing fields: "
                    + ", ".join(missing_revision_fields)
                    + "."
                )
        try:
            revision = parse_spec_revision(raw_revision)
        except ValueError as exc:
            raise GraphSpecDecodeError(str(exc)) from exc
    return spec_id, spec_kind, revision, metadata


def _prepare_graph_node_payload(
    item: Any,
    *,
    index: int,
    strict: bool,
    used_ids: set[str],
    metadata: Dict[str, Any],
    schema_version_from: str,
) -> tuple[Any, Dict[str, Any]]:
    if not isinstance(item, dict):
        return item, metadata
    prepared = dict(item)
    raw_id = str(prepared.get("id") or "").strip()
    if strict and not raw_id:
        raise GraphSpecDecodeError(
            f"Graph node at index {index} is missing id."
        )
    node_id = _deterministic_graph_id(
        raw_id,
        prefix="legacy-node",
        index=index,
        used_ids=used_ids,
    )
    if not raw_id:
        metadata = _append_migration_warning(
            metadata,
            schema_version_from=schema_version_from,
            message="missing_node_id",
            collection="nodes",
            index=index,
            assigned_id=node_id,
        )
    elif node_id != raw_id:
        if strict:
            raise GraphSpecDecodeError(f"Duplicate graph node id: {raw_id!r}.")
        metadata = _append_migration_warning(
            metadata,
            schema_version_from=schema_version_from,
            message="duplicate_node_id",
            collection="nodes",
            index=index,
            original_id=raw_id,
            assigned_id=node_id,
        )
    prepared["id"] = node_id
    if strict:
        reject_unknown_fields(
            prepared,
            allowed_fields=_GRAPH_NODE_FIELDS,
            error_type=GraphSpecDecodeError,
            path=f"Graph node at index {index}",
        )
        missing_fields = [
            field_name
            for field_name in (
                "node_type",
                "title",
                "role",
                "enabled",
                "params",
                "inputs",
                "outputs",
                "position",
                "metadata",
            )
            if field_name not in prepared
        ]
        if missing_fields:
            raise GraphSpecDecodeError(
                f"Graph node at index {index} is missing fields: "
                + ", ".join(missing_fields)
                + "."
            )
        if not isinstance(prepared.get("enabled"), bool):
            raise GraphSpecDecodeError(
                f"Graph node at index {index} enabled must be a boolean."
            )
    role = str(prepared.get("role") or GraphNodeRole.METHOD.value).strip()
    if strict and role not in {item.value for item in GraphNodeRole}:
        raise GraphSpecDecodeError(
            f"Graph node at index {index} has unknown role {role!r}."
        )
    for field_name in ("params", "metadata"):
        value = prepared.get(field_name, {})
        if not isinstance(value, dict):
            if strict:
                raise GraphSpecDecodeError(
                    f"Graph node at index {index} {field_name} must be an object."
                )
            metadata = _append_migration_warning(
                metadata,
                schema_version_from=schema_version_from,
                message=f"node_{field_name}_not_object",
                collection="nodes",
                index=index,
                value_type=type(value).__name__,
            )
            prepared[field_name] = {}
    for field_name in ("inputs", "outputs"):
        value = prepared.get(field_name, [])
        if not isinstance(value, list):
            if strict:
                raise GraphSpecDecodeError(
                    f"Graph node at index {index} {field_name} must be a list."
                )
            metadata = _append_migration_warning(
                metadata,
                schema_version_from=schema_version_from,
                message=f"node_{field_name}_not_list",
                collection="nodes",
                index=index,
                value_type=type(value).__name__,
            )
            prepared[field_name] = []
            continue
        invalid_port = next(
            (
                port_index
                for port_index, port in enumerate(value)
                if deserialize_graph_port(port) is None
            ),
            None,
        )
        if strict and invalid_port is not None:
            raise GraphSpecDecodeError(
                f"Graph node at index {index} {field_name} port at index "
                f"{invalid_port} is malformed."
            )
        if strict:
            for port_index, port in enumerate(value):
                reject_unknown_fields(
                    port,
                    allowed_fields=_GRAPH_PORT_FIELDS,
                    error_type=GraphSpecDecodeError,
                    path=(
                        f"Graph node at index {index} {field_name} "
                        f"port at index {port_index}"
                    ),
                )
                missing_port_fields = [
                    key for key in _GRAPH_PORT_FIELDS if key not in port
                ]
                if missing_port_fields:
                    raise GraphSpecDecodeError(
                        f"Graph node at index {index} {field_name} port at "
                        f"index {port_index} is missing fields: "
                        + ", ".join(sorted(missing_port_fields))
                        + "."
                    )
                if not isinstance(port.get("optional"), bool) or not isinstance(
                    port.get("multi_input"),
                    bool,
                ):
                    raise GraphSpecDecodeError(
                        f"Graph node at index {index} {field_name} port at "
                        f"index {port_index} boolean flags are malformed."
                    )
    position = prepared.get("position")
    if strict:
        if not isinstance(position, list) or len(position) != 2:
            raise GraphSpecDecodeError(
                f"Graph node at index {index} position must be a two-item list."
            )
        try:
            float(position[0])
            float(position[1])
        except (TypeError, ValueError) as exc:
            raise GraphSpecDecodeError(
                f"Graph node at index {index} position must be numeric."
            ) from exc
    return prepared, metadata


def _prepare_graph_edge_payload(
    item: Any,
    *,
    index: int,
    strict: bool,
    used_ids: set[str],
    metadata: Dict[str, Any],
    schema_version_from: str,
) -> tuple[Any, Dict[str, Any]]:
    if not isinstance(item, dict):
        return item, metadata
    prepared = dict(item)
    raw_id = str(prepared.get("id") or "").strip()
    if strict and not raw_id:
        raise GraphSpecDecodeError(
            f"Graph edge at index {index} is missing id."
        )
    edge_id = _deterministic_graph_id(
        raw_id,
        prefix="legacy-edge",
        index=index,
        used_ids=used_ids,
    )
    if not raw_id:
        metadata = _append_migration_warning(
            metadata,
            schema_version_from=schema_version_from,
            message="missing_edge_id",
            collection="edges",
            index=index,
            assigned_id=edge_id,
        )
    elif edge_id != raw_id:
        if strict:
            raise GraphSpecDecodeError(f"Duplicate graph edge id: {raw_id!r}.")
        metadata = _append_migration_warning(
            metadata,
            schema_version_from=schema_version_from,
            message="duplicate_edge_id",
            collection="edges",
            index=index,
            original_id=raw_id,
            assigned_id=edge_id,
        )
    prepared["id"] = edge_id
    if strict:
        reject_unknown_fields(
            prepared,
            allowed_fields=_GRAPH_EDGE_FIELDS,
            error_type=GraphSpecDecodeError,
            path=f"Graph edge at index {index}",
        )
        missing_fields = [
            field_name
            for field_name in (
                "source_node_id",
                "source_port_key",
                "target_node_id",
                "target_port_key",
                "input_order",
                "enabled",
                "metadata",
            )
            if field_name not in prepared
        ]
        if missing_fields:
            raise GraphSpecDecodeError(
                f"Graph edge at index {index} is missing fields: "
                + ", ".join(missing_fields)
                + "."
            )
        if not isinstance(prepared.get("enabled"), bool):
            raise GraphSpecDecodeError(
                f"Graph edge at index {index} enabled must be a boolean."
            )
    if type(prepared.get("input_order")) is not int or prepared["input_order"] < 0:
        raise GraphSpecDecodeError(
            f"Graph edge at index {index} requires a non-negative integer input_order."
        )
    edge_metadata = prepared.get("metadata", {})
    if not isinstance(edge_metadata, dict):
        if strict:
            raise GraphSpecDecodeError(
                f"Graph edge at index {index} metadata must be an object."
            )
        metadata = _append_migration_warning(
            metadata,
            schema_version_from=schema_version_from,
            message="edge_metadata_not_object",
            collection="edges",
            index=index,
            value_type=type(edge_metadata).__name__,
        )
        prepared["metadata"] = {}
    return prepared, metadata


def _deterministic_graph_id(
    value: str,
    *,
    prefix: str,
    index: int,
    used_ids: set[str],
) -> str:
    candidate = str(value or "").strip() or f"{prefix}-{int(index) + 1}"
    base = candidate
    suffix = 2
    while candidate in used_ids:
        candidate = f"{base}-{suffix}"
        suffix += 1
    used_ids.add(candidate)
    return candidate


def _parse_execution_family(value: Any) -> str:
    family = str(value or "").strip().lower()
    if family not in {"frame", "temporal"}:
        raise ValueError(
            f"Unknown graph execution family {value!r}; "
            "expected 'frame' or 'temporal'."
        )
    return family


def _parse_graph_output_binding(
    value: Any,
    *,
    allow_none: bool,
) -> GraphOutputBinding | None:
    if value is None:
        if allow_none:
            return None
        raise ValueError("Graph output binding is required.")
    if isinstance(value, GraphOutputBinding):
        return GraphOutputBinding(
            result_node_id=value.result_node_id,
            preview_node_id=value.preview_node_id,
        )
    if not isinstance(value, dict):
        raise ValueError("Graph output binding must be an object.")
    return GraphOutputBinding(
        result_node_id=value.get("result_node_id", ""),
        preview_node_id=value.get("preview_node_id", ""),
    )


def _infer_graph_output_binding_from_nodes(
    nodes: Iterable[GraphNodeSpec],
) -> GraphOutputBinding:
    enabled_nodes = [
        node
        for node in tuple(nodes or ())
        if bool(getattr(node, "enabled", True))
    ]
    result_node = next(
        (
            node
            for node in enabled_nodes
            if str(getattr(node, "node_type", "") or "") == "result_output"
        ),
        None,
    )
    preview_node = next(
        (
            node
            for node in enabled_nodes
            if str(getattr(node, "node_type", "") or "") == "preview_output"
        ),
        None,
    )
    return GraphOutputBinding(
        result_node_id=str(getattr(result_node, "id", "") or ""),
        preview_node_id=str(getattr(preview_node, "id", "") or ""),
    )


def infer_graph_output_binding(spec: GraphSpec) -> GraphOutputBinding:
    return _infer_graph_output_binding_from_nodes(
        tuple(getattr(spec, "nodes", ()) or ())
    )


def resolve_graph_output_binding(spec: GraphSpec) -> GraphOutputBinding:
    binding = _parse_graph_output_binding(
        getattr(spec, "output_binding", None),
        allow_none=True,
    )
    if binding is not None:
        return binding
    return GraphOutputBinding()
