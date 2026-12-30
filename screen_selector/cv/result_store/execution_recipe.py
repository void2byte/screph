"""Canonical Qt-free execution recipe graph used by apply, results and codegen."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
import hashlib
import importlib.metadata
import json
import platform
from pathlib import PurePosixPath
from typing import Any, Iterable, Mapping

from screen_selector.cv.methods.core.presentation_policy import (
    CVPresentationEligibility,
    validate_presentation_method,
    validate_presentation_pipeline,
)


RECIPE_SCHEMA_VERSION = 3


def _package_version(*names: str) -> str:
    for name in names:
        try:
            return importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            continue
    return "unknown"


def _default_implementation_provenance() -> dict[str, Any]:
    return {
        "producer": "Screph",
        "recipe_builder_version": str(RECIPE_SCHEMA_VERSION),
        "backend_id": "screph.cv.method_registry",
        "python_version": platform.python_version(),
        "numpy_version": _package_version("numpy"),
        "opencv_version": _package_version(
            "opencv-python", "opencv-contrib-python", "opencv-python-headless"
        ),
    }


class CVExecutionRecipeNodeKind(StrEnum):
    SOURCE = "source"
    IDENTITY = "identity"
    METHOD = "method"
    GRAPH_SOURCE = "graph_source"
    GRAPH_UTILITY = "graph_utility"
    GRAPH_CONTROL = "graph_control"
    GRAPH_SINK = "graph_sink"
    OUTPUT = "output"
    PRESENTATION_PIPELINE = "presentation_pipeline"
    ROI_CROP = "roi_crop"
    MAIN_ROI_PIPELINE = "main_roi_pipeline"


class CVRecipeInputSource(StrEnum):
    CANONICAL_SOURCE = "canonical_source"
    PRESENTATION_MATERIAL = "presentation_material"
    NODE_OUTPUT = "node_output"


def _safe(value: Any, *, path="root") -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (list, tuple)):
        return [_safe(item, path=f"{path}[]") for item in value]
    if isinstance(value, Mapping):
        return {str(key): _safe(item, path=f"{path}.{key}") for key, item in value.items()}
    raise TypeError(f"Execution recipe value is not JSON-safe at {path}: {type(value).__name__}")


@dataclass(frozen=True, slots=True)
class CVExecutionResourceRef:
    resource_id: str
    kind: str
    content_hash: str
    version: str = ""
    artifact_ref: str = ""

    def __post_init__(self) -> None:
        if not self.resource_id or not self.kind or not self.content_hash:
            raise ValueError("recipe resources require id, kind and content hash")
        if self.artifact_ref:
            normalized = str(self.artifact_ref).replace("\\", "/")
            path = PurePosixPath(normalized)
            if path.is_absolute() or ".." in path.parts:
                raise ValueError("recipe resource artifact_ref must be portable")
            object.__setattr__(self, "artifact_ref", normalized)

    def to_dict(self):
        payload = {"resource_id": self.resource_id, "kind": self.kind, "content_hash": self.content_hash, "version": self.version}
        if self.artifact_ref:
            payload["artifact_ref"] = self.artifact_ref
        return payload


@dataclass(frozen=True, slots=True)
class CVExecutionLineage:
    canonical_source_ref: str
    source_revision: int
    context_revision: int
    input_presentation_id: str = ""
    input_material_revision: int = 0
    applied_pipeline_revision: int = 0

    def __post_init__(self) -> None:
        if not self.canonical_source_ref:
            raise ValueError("recipe lineage requires canonical_source_ref")
        if self.source_revision < 0 or self.context_revision < 0:
            raise ValueError("recipe lineage revisions must be non-negative")
        if self.input_presentation_id and (
            self.input_material_revision <= 0 or self.applied_pipeline_revision <= 0
        ):
            raise ValueError("derived recipe lineage requires presentation, material and applied-pipeline revisions")

    @property
    def derived(self) -> bool:
        return bool(self.input_presentation_id)

    def to_dict(self):
        return {
            "canonical_source_ref": self.canonical_source_ref,
            "source_revision": self.source_revision,
            "context_revision": self.context_revision,
            "input_presentation_id": self.input_presentation_id,
            "input_material_revision": self.input_material_revision,
            "applied_pipeline_revision": self.applied_pipeline_revision,
        }


@dataclass(frozen=True, slots=True)
class CVExecutionRecipeInput:
    input_id: str
    source: CVRecipeInputSource
    data_kind: str
    source_ref: str
    source_revision: int
    context_revision: int
    presentation_id: str = ""
    material_revision: int = 0
    applied_pipeline_revision: int = 0
    pixel_format: str = ""
    color_space: str = ""
    shape: tuple[int, ...] = ()
    dtype: str = ""
    coordinate_space: str = ""
    mapping_ref: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "source", CVRecipeInputSource(self.source))
        kind = str(self.data_kind or "").lower()
        if kind not in {"image", "mask"}:
            raise ValueError("recipe input data_kind must be IMAGE or MASK")
        object.__setattr__(self, "data_kind", kind)
        if not self.input_id or not self.source_ref:
            raise ValueError("recipe input requires identity and source_ref")
        if any(value < 0 for value in (self.source_revision, self.context_revision, self.material_revision, self.applied_pipeline_revision)):
            raise ValueError("recipe input revisions must be non-negative")
        if self.source is CVRecipeInputSource.PRESENTATION_MATERIAL and (
            not self.presentation_id
            or self.material_revision <= 0
            or self.applied_pipeline_revision <= 0
        ):
            raise ValueError("derived presentation input requires presentation/material/applied-pipeline revisions")
        shape = tuple(int(value) for value in tuple(self.shape or ()))
        if any(value < 0 for value in shape):
            raise ValueError("recipe input shape must be non-negative")
        object.__setattr__(self, "shape", shape)

    def to_dict(self):
        payload = {
            "input_id": self.input_id, "source": self.source.value, "data_kind": self.data_kind,
            "source_ref": self.source_ref, "source_revision": self.source_revision,
            "context_revision": self.context_revision, "presentation_id": self.presentation_id,
            "material_revision": self.material_revision,
            "applied_pipeline_revision": self.applied_pipeline_revision,
        }
        optional = {
            "pixel_format": self.pixel_format,
            "color_space": self.color_space,
            "shape": list(self.shape),
            "dtype": self.dtype,
            "coordinate_space": self.coordinate_space,
            "mapping_ref": self.mapping_ref,
        }
        payload.update(
            {key: value for key, value in optional.items() if value not in ("", [])}
        )
        return payload


@dataclass(frozen=True, slots=True)
class CVExecutionRecipeStep:
    step_id: str
    method_key: str
    params: Mapping[str, Any]
    settings: Mapping[str, Any] = field(default_factory=dict)
    resources: tuple[CVExecutionResourceRef, ...] = ()
    seed: int | None = None
    settings_dependency_keys: tuple[str, ...] = ()
    settings_scope: str = "unknown"

    def __post_init__(self) -> None:
        if not self.step_id or not self.method_key:
            raise ValueError("recipe step requires step_id and method_key")
        params, settings = _safe(self.params, path=f"step.{self.step_id}.params"), _safe(self.settings, path=f"step.{self.step_id}.settings")
        if not isinstance(params, dict) or not isinstance(settings, dict):
            raise TypeError("recipe params/settings must be objects")
        object.__setattr__(self, "params", params)
        object.__setattr__(self, "settings", settings)
        object.__setattr__(self, "resources", tuple(self.resources))
        object.__setattr__(
            self,
            "settings_dependency_keys",
            tuple(str(item) for item in self.settings_dependency_keys),
        )

    def to_dict(self):
        payload = {
            "step_id": self.step_id, "method_key": self.method_key,
            "params": _safe(self.params), "settings": _safe(self.settings),
            "resources": [item.to_dict() for item in self.resources], "seed": self.seed,
        }
        if self.settings_dependency_keys:
            payload["settings_dependency_keys"] = list(
                self.settings_dependency_keys
            )
        if self.settings_scope != "unknown":
            payload["settings_scope"] = self.settings_scope
        return payload


@dataclass(frozen=True, slots=True)
class CVExecutionRecipeNode:
    node_id: str
    kind: CVExecutionRecipeNodeKind
    input_ids: tuple[str, ...] = ()
    steps: tuple[CVExecutionRecipeStep, ...] = ()
    output_kind: str = "image"
    params: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "kind", CVExecutionRecipeNodeKind(self.kind))
        if not self.node_id:
            raise ValueError("recipe node_id must be non-empty")
        if self.kind in {CVExecutionRecipeNodeKind.PRESENTATION_PIPELINE, CVExecutionRecipeNodeKind.MAIN_ROI_PIPELINE, CVExecutionRecipeNodeKind.METHOD} and not self.steps:
            raise ValueError("method/pipeline recipe node requires normalized steps")
        object.__setattr__(self, "input_ids", tuple(self.input_ids))
        object.__setattr__(self, "steps", tuple(self.steps))
        object.__setattr__(self, "params", _safe(self.params, path=f"node.{self.node_id}.params"))

    def to_dict(self):
        return {
            "node_id": self.node_id, "kind": self.kind.value,
            "input_ids": list(self.input_ids), "steps": [item.to_dict() for item in self.steps],
            "output_kind": self.output_kind, "params": _safe(self.params),
        }


@dataclass(frozen=True, slots=True)
class CVExecutionRecipeEdge:
    source_node_id: str
    source_output: str
    target_node_id: str
    target_input: str
    input_order: int = 0

    def __post_init__(self) -> None:
        if not all((self.source_node_id, self.source_output, self.target_node_id, self.target_input)):
            raise ValueError("recipe edge fields must be non-empty")
        if type(self.input_order) is not int or self.input_order < 0:
            raise ValueError("recipe input_order must be a non-negative integer")
        if self.source_node_id == self.target_node_id:
            raise ValueError("recipe node cannot reference itself")

    def to_dict(self):
        return {
            "source_node_id": self.source_node_id, "source_output": self.source_output,
            "target_node_id": self.target_node_id, "target_input": self.target_input,
            "input_order": self.input_order,
        }


@dataclass(frozen=True, slots=True)
class CVExecutionRecipeGraph:
    recipe_id: str
    cv_mode: str
    lineage: CVExecutionLineage
    inputs: tuple[CVExecutionRecipeInput, ...]
    nodes: tuple[CVExecutionRecipeNode, ...]
    edges: tuple[CVExecutionRecipeEdge, ...] = ()
    execution_settings: Mapping[str, Any] = field(default_factory=dict)
    resources: tuple[CVExecutionResourceRef, ...] = ()
    implementation_provenance: Mapping[str, Any] = field(default_factory=dict)
    declared_output_contract: Mapping[str, Any] = field(default_factory=dict)
    reproducibility: Mapping[str, Any] = field(default_factory=dict)
    root_node_id: str = ""
    schema_version: int = RECIPE_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not self.recipe_id or not self.cv_mode:
            raise ValueError("recipe requires stable identity and cv_mode")
        object.__setattr__(self, "inputs", tuple(self.inputs))
        object.__setattr__(self, "nodes", tuple(self.nodes))
        object.__setattr__(
            self,
            "edges",
            tuple(
                sorted(
                    self.edges,
                    key=lambda edge: (
                        edge.target_node_id,
                        edge.target_input,
                        edge.input_order,
                    ),
                )
            ),
        )
        if int(self.schema_version) >= 2:
            node_ids = {node.node_id for node in self.nodes}
            dependencies = {
                node.node_id: {
                    item for item in node.input_ids if item in node_ids
                }
                for node in self.nodes
            }
            for edge in self.edges:
                if edge.target_node_id in dependencies:
                    dependencies[edge.target_node_id].add(edge.source_node_id)
            ordered: list[CVExecutionRecipeNode] = []
            pending = list(self.nodes)
            while pending:
                ready = sorted(
                    [
                    node
                    for node in pending
                    if dependencies[node.node_id].issubset(
                        {item.node_id for item in ordered}
                    )
                    ],
                    key=lambda node: node.node_id,
                )
                if not ready:
                    break
                for node in ready:
                    ordered.append(node)
                    pending.remove(node)
            if not pending:
                object.__setattr__(self, "nodes", tuple(ordered))
        object.__setattr__(self, "resources", tuple(self.resources))
        object.__setattr__(self, "execution_settings", _safe(self.execution_settings, path="execution_settings"))
        implementation = dict(self.implementation_provenance or {})
        output_contract = dict(self.declared_output_contract or {})
        reproducibility = dict(self.reproducibility or {})
        if int(self.schema_version) >= 2:
            referenced = {
                upstream
                for node in self.nodes
                for upstream in node.input_ids
                if upstream in {candidate.node_id for candidate in self.nodes}
            }
            referenced.update(edge.source_node_id for edge in self.edges)
            terminals = [
                node for node in self.nodes if node.node_id not in referenced
            ]
            root_node_id = str(self.root_node_id or "")
            if not root_node_id and len(terminals) == 1:
                root_node_id = terminals[0].node_id
            object.__setattr__(self, "root_node_id", root_node_id)
            if not implementation:
                implementation = _default_implementation_provenance()
            if not output_contract:
                if len(terminals) == 1:
                    output_contract = {
                        "root_node_id": terminals[0].node_id,
                        "data_kind": str(terminals[0].output_kind or "result"),
                    }
            if not reproducibility:
                input_contract_complete = all(
                    item.pixel_format
                    and item.color_space
                    and item.shape
                    and item.dtype
                    and item.coordinate_space
                    and item.mapping_ref
                    for item in self.inputs
                )
                step_scopes_complete = all(
                    step.settings_scope in {"declared", "declared_none"}
                    for node in self.nodes
                    for step in node.steps
                )
                issues = []
                if not input_contract_complete:
                    issues.append("input_pixel_contract_incomplete")
                if not step_scopes_complete:
                    issues.append("settings_scope_unknown")
                issues.extend(
                    [
                        "catalog_identity_unresolved",
                        "reproducibility_proof_missing",
                    ]
                )
                reproducibility = {
                    "status": "non_reproducible",
                    "settings_scope": (
                        "descriptor_declared"
                        if step_scopes_complete
                        else "unknown"
                    ),
                    "catalog_identity": "unresolved",
                    "issues": issues,
                }
            else:
                status = str(
                    reproducibility.get("status") or "non_reproducible"
                )
                catalog_identity = str(
                    reproducibility.get("catalog_identity") or ""
                ).strip()
                if status == "reproducible" and (
                    not catalog_identity or catalog_identity == "unresolved"
                ):
                    issues = list(reproducibility.get("issues") or ())
                    if "catalog_identity_unresolved" not in issues:
                        issues.append("catalog_identity_unresolved")
                    reproducibility["status"] = "non_reproducible"
                    reproducibility["catalog_identity"] = "unresolved"
                    reproducibility["issues"] = issues
        object.__setattr__(
            self,
            "implementation_provenance",
            _safe(implementation, path="implementation_provenance"),
        )
        object.__setattr__(
            self,
            "declared_output_contract",
            _safe(output_contract, path="declared_output_contract"),
        )
        object.__setattr__(
            self,
            "reproducibility",
            _safe(reproducibility, path="reproducibility"),
        )
        self.validate()

    def validate(self) -> None:
        node_ids = [item.node_id for item in self.nodes]
        if len(node_ids) != len(set(node_ids)):
            raise ValueError("recipe node ids must be unique")
        input_ids = {item.input_id for item in self.inputs}
        if len(input_ids) != len(self.inputs):
            raise ValueError("recipe input ids must be unique")
        for item in self.inputs:
            if (
                item.source_revision != self.lineage.source_revision
                or item.context_revision != self.lineage.context_revision
            ):
                raise ValueError("recipe input revisions must match lineage")
            if item.source is CVRecipeInputSource.PRESENTATION_MATERIAL and (
                item.presentation_id != self.lineage.input_presentation_id
                or item.material_revision != self.lineage.input_material_revision
                or item.applied_pipeline_revision != self.lineage.applied_pipeline_revision
            ):
                raise ValueError("derived recipe input revisions must match presentation lineage")
        node_set = set(node_ids)
        graph = {node_id: [] for node_id in node_ids}
        for node in self.nodes:
            missing_inputs = set(node.input_ids) - input_ids - node_set
            if missing_inputs:
                raise ValueError(f"recipe node references missing input/upstream: {sorted(missing_inputs)}")
            if node.node_id in node.input_ids:
                raise ValueError("recipe node cannot reference itself")
            for upstream_id in node.input_ids:
                if upstream_id in node_set:
                    graph[upstream_id].append(node.node_id)
        positions = set()
        for edge in self.edges:
            if edge.source_node_id not in node_set or edge.target_node_id not in node_set:
                raise ValueError("recipe edge references missing upstream node")
            position = (edge.target_node_id, edge.target_input, edge.input_order)
            if position in positions:
                raise ValueError(f"duplicate recipe input position {position}")
            positions.add(position)
            graph[edge.source_node_id].append(edge.target_node_id)
        visiting, visited = set(), set()
        def visit(node_id):
            if node_id in visiting:
                raise ValueError("recipe graph contains a cycle")
            if node_id in visited:
                return
            visiting.add(node_id)
            for child in graph[node_id]: visit(child)
            visiting.remove(node_id); visited.add(node_id)
        for node_id in node_ids: visit(node_id)
        kinds = {node.kind for node in self.nodes}
        is_derived_roi = self.lineage.derived and bool(
            self.execution_settings.get("roi_input_token")
        )
        if is_derived_roi and (
            CVExecutionRecipeNodeKind.ROI_CROP not in kinds
            or not (
                CVExecutionRecipeNodeKind.PRESENTATION_PIPELINE in kinds
                or CVExecutionRecipeNodeKind.IDENTITY in kinds
            )
        ):
            raise ValueError(
                "derived recipe must explicitly contain applied presentation lineage and roi_crop"
            )
        if int(self.schema_version) >= 2:
            if not self.root_node_id or self.root_node_id not in node_set:
                raise ValueError("recipe requires exactly one root output node")
            if str(self.declared_output_contract.get("root_node_id") or "") != (
                self.root_node_id
            ):
                raise ValueError(
                    "declared output contract must reference the recipe root node"
                )

    def canonical_dict(self) -> dict[str, Any]:
        payload = {
            "schema_version": self.schema_version, "recipe_id": self.recipe_id,
            "cv_mode": self.cv_mode, "lineage": self.lineage.to_dict(),
            "inputs": [item.to_dict() for item in self.inputs],
            "nodes": [item.to_dict() for item in self.nodes],
            "edges": [item.to_dict() for item in self.edges],
            "execution_settings": _safe(self.execution_settings),
            "resources": [item.to_dict() for item in self.resources],
        }
        if int(self.schema_version) >= 2:
            payload.update(
                {
                    "implementation_provenance": _safe(
                        self.implementation_provenance
                    ),
                    "declared_output_contract": _safe(
                        self.declared_output_contract
                    ),
                    "reproducibility": _safe(self.reproducibility),
                    "root_node_id": self.root_node_id,
                }
            )
        return payload

    @property
    def recipe_hash(self) -> str:
        payload = json.dumps(self.canonical_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        return {**self.canonical_dict(), "recipe_hash": self.recipe_hash}

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "CVExecutionRecipeGraph":
        data = dict(payload)
        supplied_hash = str(data.pop("recipe_hash", "") or "")
        data["lineage"] = CVExecutionLineage(**data["lineage"])
        data["inputs"] = tuple(CVExecutionRecipeInput(**item) for item in data.get("inputs", ()))
        resources = lambda rows: tuple(CVExecutionResourceRef(**item) for item in rows)
        nodes = []
        for item in data.get("nodes", ()):
            node = dict(item)
            steps = []
            for raw_step in node.get("steps", ()):
                step = dict(raw_step)
                step["resources"] = resources(step.get("resources", ()))
                steps.append(CVExecutionRecipeStep(**step))
            node["steps"] = tuple(steps)
            nodes.append(CVExecutionRecipeNode(**node))
        data["nodes"] = tuple(nodes)
        if any("input_order" not in item for item in data.get("edges", ())):
            raise ValueError("recipe edges require input_order")
        data["edges"] = tuple(CVExecutionRecipeEdge(**item) for item in data.get("edges", ()))
        data["resources"] = resources(data.get("resources", ()))
        graph = cls(**data)
        if supplied_hash and supplied_hash != graph.recipe_hash:
            raise ValueError("execution recipe hash mismatch")
        return graph


class CVExecutionRecipeBuilder:
    """Normalize effective params before they can become an applied recipe."""

    def __init__(self, *, descriptor_resolver, params_normalizer) -> None:
        self._descriptor_resolver = descriptor_resolver
        self._params_normalizer = params_normalizer

    def build_steps(self, steps: Iterable[Mapping[str, Any]], *, presentation=False, settings_snapshot=None, resources=None):
        result, descriptors = [], []
        settings_snapshot, resources = dict(settings_snapshot or {}), dict(resources or {})
        for index, raw in enumerate(steps):
            method_key = str(raw.get("method_key") or raw.get("step_type") or "")
            descriptor = self._descriptor_resolver(method_key)
            if descriptor is None:
                raise ValueError(f"Unknown recipe method: {method_key}")
            normalized = self._params_normalizer(method_key, dict(raw.get("params") or {}))
            if not isinstance(normalized, Mapping):
                raise TypeError("params normalizer must return an object")
            dependency_keys = tuple(getattr(descriptor, "settings_dependency_keys", ()) or ())
            selected_settings = {key: settings_snapshot[key] for key in dependency_keys if key in settings_snapshot}
            missing_settings = [key for key in dependency_keys if key not in selected_settings]
            if missing_settings:
                raise ValueError("Missing declared execution settings: " + ", ".join(missing_settings))
            required_resources = tuple(getattr(descriptor, "resource_requirements", ()) or ())
            selected_resources = []
            for key in required_resources:
                resource = resources.get(key)
                if not isinstance(resource, CVExecutionResourceRef):
                    raise ValueError(f"Missing typed execution resource: {key}")
                selected_resources.append(resource)
            seed_key = str(getattr(descriptor, "seed_requirement", "") or "")
            seed = normalized.get(seed_key) if seed_key else None
            if seed_key and seed is None:
                raise ValueError(f"Missing deterministic seed parameter: {seed_key}")
            result.append(CVExecutionRecipeStep(
                step_id=str(raw.get("step_id") or raw.get("id") or f"step-{index}"),
                method_key=method_key, params=dict(normalized), settings=selected_settings,
                resources=tuple(selected_resources), seed=int(seed) if seed is not None else None,
                settings_dependency_keys=dependency_keys,
                settings_scope=("declared" if dependency_keys else "declared_none"),
            ))
            descriptors.append(descriptor)
        if presentation:
            decision = validate_presentation_pipeline(descriptors)
            if not decision.allowed:
                raise ValueError(f"{decision.code}: {decision.message}")
        if not result:
            raise ValueError("execution recipe pipeline must contain at least one step")
        return tuple(result)

    def build_single(
        self,
        *,
        recipe_id: str,
        cv_mode: str,
        lineage: CVExecutionLineage,
        input_contract: CVExecutionRecipeInput,
        method_key: str,
        params: Mapping[str, Any],
        settings_snapshot=None,
        resources=None,
        presentation: bool = False,
        reproducibility: Mapping[str, Any] | None = None,
    ) -> CVExecutionRecipeGraph:
        return self.build_linear(
            recipe_id=recipe_id, cv_mode=cv_mode, lineage=lineage,
            input_contract=input_contract,
            steps=({"step_id": "step-0", "method_key": method_key, "params": dict(params)},),
            settings_snapshot=settings_snapshot, resources=resources,
            presentation=presentation,
            reproducibility=reproducibility,
        )

    def build_identity(
        self,
        *,
        recipe_id: str,
        cv_mode: str,
        lineage: CVExecutionLineage,
        input_contract: CVExecutionRecipeInput,
    ) -> CVExecutionRecipeGraph:
        """Describe a working-copy boundary without executing or copying pixels."""
        source_node = CVExecutionRecipeNode(
            node_id="source",
            kind=CVExecutionRecipeNodeKind.SOURCE,
            input_ids=(input_contract.input_id,),
            output_kind=input_contract.data_kind,
        )
        identity_node = CVExecutionRecipeNode(
            node_id="identity",
            kind=CVExecutionRecipeNodeKind.IDENTITY,
            input_ids=(source_node.node_id,),
            output_kind=input_contract.data_kind,
            params={"operation": "no_op"},
        )
        return CVExecutionRecipeGraph(
            recipe_id=recipe_id,
            cv_mode=cv_mode,
            lineage=lineage,
            inputs=(input_contract,),
            nodes=(source_node, identity_node),
            execution_settings={"execution": "elided_identity"},
        )

    def compose_derived_roi(
        self,
        *,
        recipe_id: str,
        cv_mode: str,
        lineage: CVExecutionLineage,
        ancestor: CVExecutionRecipeGraph,
        main_graph: CVExecutionRecipeGraph,
        roi_rect: tuple[float, float, float, float],
        roi_input_token: Mapping[str, Any],
    ) -> CVExecutionRecipeGraph:
        """Compose applied presentation lineage, explicit crop and main ROI graph."""
        if not lineage.derived:
            raise ValueError("derived ROI composition requires presentation lineage")
        if (
            ancestor.lineage.source_revision != lineage.source_revision
            or ancestor.lineage.context_revision != lineage.context_revision
        ):
            raise ValueError("ancestor recipe revisions do not match ROI lineage")
        ancestor_node_ids = {node.node_id for node in ancestor.nodes}
        outgoing = {node_id: 0 for node_id in ancestor_node_ids}
        for node in ancestor.nodes:
            for input_id in node.input_ids:
                if input_id in outgoing:
                    outgoing[input_id] += 1
        for edge in ancestor.edges:
            outgoing[edge.source_node_id] += 1
        terminals = [node for node in ancestor.nodes if outgoing[node.node_id] == 0]
        if len(terminals) != 1:
            raise ValueError("ancestor presentation recipe must have one terminal output")
        if str(terminals[0].output_kind or "").lower() != "image":
            raise ValueError("main ROI requires an IMAGE ancestor recipe output")

        ancestor_map = {
            node.node_id: f"presentation.{node.node_id}" for node in ancestor.nodes
        }
        ancestor_nodes = tuple(
            CVExecutionRecipeNode(
                node_id=ancestor_map[node.node_id],
                kind=node.kind,
                input_ids=tuple(
                    ancestor_map.get(input_id, input_id)
                    for input_id in node.input_ids
                ),
                steps=node.steps,
                output_kind=node.output_kind,
                params=node.params,
            )
            for node in ancestor.nodes
        )
        ancestor_edges = tuple(
            CVExecutionRecipeEdge(
                ancestor_map[edge.source_node_id],
                edge.source_output,
                ancestor_map[edge.target_node_id],
                edge.target_input,
                edge.input_order,
            )
            for edge in ancestor.edges
        )
        crop = CVExecutionRecipeNode(
            node_id="roi_crop",
            kind=CVExecutionRecipeNodeKind.ROI_CROP,
            input_ids=(ancestor_map[terminals[0].node_id],),
            output_kind="image",
            params={
                "rect": [float(value) for value in roi_rect],
                "input_token": _safe(roi_input_token, path="roi_input_token"),
            },
        )

        main_source_ids = {
            node.node_id
            for node in main_graph.nodes
            if node.kind is CVExecutionRecipeNodeKind.SOURCE
        }
        main_input_ids = {item.input_id for item in main_graph.inputs}
        retained_main = tuple(
            node for node in main_graph.nodes if node.node_id not in main_source_ids
        )
        main_map = {node.node_id: f"main.{node.node_id}" for node in retained_main}

        def main_input(input_id: str) -> str:
            if input_id in main_source_ids or input_id in main_input_ids:
                return crop.node_id
            return main_map.get(input_id, input_id)

        main_nodes = tuple(
            CVExecutionRecipeNode(
                node_id=main_map[node.node_id],
                kind=node.kind,
                input_ids=tuple(main_input(item) for item in node.input_ids),
                steps=node.steps,
                output_kind=node.output_kind,
                params=node.params,
            )
            for node in retained_main
        )
        main_edges = []
        for edge in main_graph.edges:
            source_id = main_input(edge.source_node_id)
            target_id = main_map.get(edge.target_node_id)
            if target_id is None:
                continue
            main_edges.append(
                CVExecutionRecipeEdge(
                    source_id,
                    edge.source_output,
                    target_id,
                    edge.target_input,
                    edge.input_order,
                )
            )
        resources = {
            (item.resource_id, item.kind, item.content_hash, item.version): item
            for item in (*ancestor.resources, *main_graph.resources)
        }
        ancestor_reproducibility = dict(ancestor.reproducibility or {})
        main_reproducibility = dict(main_graph.reproducibility or {})
        ancestor_status = str(
            ancestor_reproducibility.get("status") or "non_reproducible"
        )
        main_status = str(
            main_reproducibility.get("status") or "non_reproducible"
        )
        reproducibility_issues = tuple(
            dict.fromkeys(
                str(item or "").strip()
                for item in (
                    *tuple(ancestor_reproducibility.get("issues") or ()),
                    *tuple(main_reproducibility.get("issues") or ()),
                )
                if str(item or "").strip()
            )
        )
        catalog_identities = {
            str(item or "").strip()
            for item in (
                ancestor_reproducibility.get("catalog_identity"),
                main_reproducibility.get("catalog_identity"),
            )
            if str(item or "").strip()
        }
        catalog_identity = (
            next(iter(catalog_identities))
            if len(catalog_identities) == 1
            else "unresolved"
        )
        if (
            catalog_identity == "unresolved"
            and "catalog_identity_unresolved" not in reproducibility_issues
        ):
            reproducibility_issues = (
                *reproducibility_issues,
                "catalog_identity_unresolved",
            )
        return CVExecutionRecipeGraph(
            recipe_id=recipe_id,
            cv_mode=cv_mode,
            lineage=lineage,
            inputs=ancestor.inputs,
            nodes=(*ancestor_nodes, crop, *main_nodes),
            edges=(*ancestor_edges, *main_edges),
            execution_settings={
                **dict(main_graph.execution_settings),
                "ancestor_recipe_id": ancestor.recipe_id,
                "ancestor_recipe_hash": ancestor.recipe_hash,
                "roi_input_token": _safe(
                    roi_input_token,
                    path="execution_settings.roi_input_token",
                ),
            },
            resources=tuple(resources.values()),
            implementation_provenance={
                "composer": _default_implementation_provenance(),
                "ancestor": dict(ancestor.implementation_provenance),
                "main": dict(main_graph.implementation_provenance),
            },
            reproducibility={
                "status": (
                    "reproducible"
                    if ancestor_status == "reproducible"
                    and main_status == "reproducible"
                    and catalog_identity != "unresolved"
                    else "non_reproducible"
                ),
                "settings_scope": "descriptor_declared",
                "catalog_identity": catalog_identity,
                "issues": list(reproducibility_issues),
            },
        )

    def build_linear(
        self,
        *,
        recipe_id: str,
        cv_mode: str,
        lineage: CVExecutionLineage,
        input_contract: CVExecutionRecipeInput,
        steps: Iterable[Mapping[str, Any]],
        settings_snapshot=None,
        resources=None,
        presentation: bool = False,
        execution_settings: Mapping[str, Any] | None = None,
        declared_output_contract: Mapping[str, Any] | None = None,
        reproducibility: Mapping[str, Any] | None = None,
    ) -> CVExecutionRecipeGraph:
        normalized = self.build_steps(
            steps, presentation=presentation,
            settings_snapshot=settings_snapshot, resources=resources,
        )
        source_node = CVExecutionRecipeNode(
            node_id="source", kind=CVExecutionRecipeNodeKind.SOURCE,
            input_ids=(input_contract.input_id,), output_kind=input_contract.data_kind,
        )
        pipeline_kind = (
            CVExecutionRecipeNodeKind.PRESENTATION_PIPELINE
            if presentation
            else CVExecutionRecipeNodeKind.MAIN_ROI_PIPELINE
        )
        pipeline = CVExecutionRecipeNode(
            node_id="pipeline", kind=pipeline_kind, input_ids=("source",),
            steps=normalized,
            output_kind=str(getattr(self._descriptor_resolver(normalized[-1].method_key), "presentation_support", "image")).replace("exact_", "") if presentation else "result",
        )
        return CVExecutionRecipeGraph(
            recipe_id=recipe_id, cv_mode=cv_mode, lineage=lineage,
            inputs=(input_contract,), nodes=(source_node, pipeline),
            edges=(CVExecutionRecipeEdge("source", "output", "pipeline", "image"),),
            execution_settings=dict(execution_settings or {}),
            resources=tuple(resources.values()) if isinstance(resources, Mapping) else (),
            declared_output_contract=dict(
                declared_output_contract or {}
            ),
            reproducibility=dict(reproducibility or {}),
            root_node_id="pipeline",
        )

    def build_derived_roi_chain(
        self,
        *,
        recipe_id: str,
        cv_mode: str,
        lineage: CVExecutionLineage,
        canonical_input: CVExecutionRecipeInput,
        presentation_steps: Iterable[Mapping[str, Any]],
        roi_rect: Mapping[str, Any],
        main_steps: Iterable[Mapping[str, Any]],
        settings_snapshot=None,
        resources=None,
    ) -> CVExecutionRecipeGraph:
        if not lineage.derived:
            raise ValueError("derived ROI chain requires derived lineage revisions")
        presentation_recipe = self.build_steps(
            presentation_steps, presentation=True,
            settings_snapshot=settings_snapshot, resources=resources,
        )
        main_recipe = self.build_steps(
            main_steps, presentation=False,
            settings_snapshot=settings_snapshot, resources=resources,
        )
        nodes = (
            CVExecutionRecipeNode("source", CVExecutionRecipeNodeKind.SOURCE, (canonical_input.input_id,), output_kind="image"),
            CVExecutionRecipeNode("presentation", CVExecutionRecipeNodeKind.PRESENTATION_PIPELINE, ("source",), presentation_recipe, output_kind="image"),
            CVExecutionRecipeNode("roi", CVExecutionRecipeNodeKind.ROI_CROP, ("presentation",), output_kind="image", params={"rect": dict(roi_rect)}),
            CVExecutionRecipeNode("main", CVExecutionRecipeNodeKind.MAIN_ROI_PIPELINE, ("roi",), main_recipe, output_kind="result"),
        )
        edges = (
            CVExecutionRecipeEdge("source", "image", "presentation", "image"),
            CVExecutionRecipeEdge("presentation", "image", "roi", "image"),
            CVExecutionRecipeEdge("roi", "image", "main", "image"),
        )
        return CVExecutionRecipeGraph(
            recipe_id=recipe_id, cv_mode=cv_mode, lineage=lineage,
            inputs=(canonical_input,), nodes=nodes, edges=edges,
            resources=tuple(resources.values()) if isinstance(resources, Mapping) else (),
        )

    def build_method_graph(
        self,
        *,
        recipe_id: str,
        cv_mode: str,
        lineage: CVExecutionLineage,
        inputs: Iterable[CVExecutionRecipeInput],
        nodes: Iterable[Mapping[str, Any]],
        edges: Iterable[CVExecutionRecipeEdge | Mapping[str, Any]],
        settings_snapshot=None,
        resources=None,
        presentation: bool = False,
        execution_settings: Mapping[str, Any] | None = None,
        declared_output_contract: Mapping[str, Any] | None = None,
        reproducibility: Mapping[str, Any] | None = None,
        root_node_id: str = "",
    ) -> CVExecutionRecipeGraph:
        recipe_nodes = []
        descriptors = []
        for raw in nodes:
            kind = CVExecutionRecipeNodeKind(
                raw.get("kind") or CVExecutionRecipeNodeKind.METHOD
            )
            steps: tuple[CVExecutionRecipeStep, ...] = ()
            if kind is CVExecutionRecipeNodeKind.METHOD:
                steps = self.build_steps(
                    (
                        {
                            "step_id": str(
                                raw.get("step_id") or raw.get("node_id")
                            ),
                            "method_key": (
                                raw.get("method_key") or raw.get("node_type")
                            ),
                            "params": raw.get("params", {}),
                        },
                    ),
                    presentation=False,
                    settings_snapshot=settings_snapshot,
                    resources=resources,
                )
                descriptor = self._descriptor_resolver(steps[0].method_key)
                descriptors.append(descriptor)
            recipe_nodes.append(CVExecutionRecipeNode(
                node_id=str(raw.get("node_id") or raw.get("id")),
                kind=kind,
                input_ids=tuple(raw.get("input_ids", ())),
                steps=steps,
                output_kind=str(raw.get("output_kind") or "result"),
                params=dict(raw.get("node_params") or {}),
            ))
        if presentation:
            for index, descriptor in enumerate(descriptors):
                decision = validate_presentation_method(descriptor, step_index=index)
                if not decision.allowed:
                    raise ValueError(f"{decision.code}: {decision.message}")
        recipe_edges = tuple(
            item if isinstance(item, CVExecutionRecipeEdge) else CVExecutionRecipeEdge(**dict(item))
            for item in edges
        )
        return CVExecutionRecipeGraph(
            recipe_id=recipe_id, cv_mode=cv_mode, lineage=lineage,
            inputs=tuple(inputs), nodes=tuple(recipe_nodes), edges=recipe_edges,
            resources=tuple(resources.values()) if isinstance(resources, Mapping) else (),
            execution_settings=dict(execution_settings or {}),
            declared_output_contract=dict(declared_output_contract or {}),
            reproducibility=dict(reproducibility or {}),
            root_node_id=str(root_node_id or ""),
        )
