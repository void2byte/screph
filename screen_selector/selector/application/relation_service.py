from __future__ import annotations

import logging
import hashlib
from copy import deepcopy
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Dict, Optional
from uuid import uuid4

from screen_selector.selector.application.mode_feature_profiles import (
    feature_profile_for_owner,
)
from screen_selector.selector.application.selector_mode import SelectorCapability
from screen_selector.selector.domain.features import ImagePrimitiveFeature
from screen_selector.selector.domain.models import (
    Edge,
    EdgeEndpoint,
    EdgeType,
    ScreenElement,
)
from screen_selector.selector.domain.relation_types import relation_type_spec
from screen_selector.selector.domain.dataset_relations import (
    canonical_dataset_model_endpoints,
    validate_dataset_model_properties,
)
from screen_selector.selector.domain.selection_subject import SelectionSubjectKind

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RelationPreflightResult:
    """Pure, transient decision owned by ``RelationService``.

    ``revision`` fences the exact graph/index state inspected by the plan.
    The result is feedback/evidence only; commit always runs preflight again.
    """

    operation: str
    revision: str
    code: str
    source: EdgeEndpoint | None = None
    target: EdgeEndpoint | None = None
    edge_type: EdgeType | None = None
    edge_id: str = ""
    detach_edge_ids: tuple[str, ...] = ()
    hierarchy_changes: tuple[tuple[str, str, str], ...] = ()

    @property
    def ok(self) -> bool:
        return self.code == "ok"


class RelationService:
    """Single mutation point for selector element and feature relations."""

    def __init__(
        self,
        *,
        graph_manager: object,
        elements_map: Dict[str, ScreenElement],
        features_map: Dict[str, ImagePrimitiveFeature] | None = None,
        mutation_guard: Callable[..., bool] | None = None,
        allow_unguarded_mutation: bool = False,
        feature_profile_owner: object | None = None,
    ) -> None:
        self.graph_manager = graph_manager
        self.elements_map = elements_map
        self.features_map = features_map if isinstance(features_map, dict) else {}
        self.mutation_guard = mutation_guard
        self.allow_unguarded_mutation = bool(allow_unguarded_mutation)
        self.feature_profile_owner = feature_profile_owner

    @property
    def revision(self) -> str:
        """Return the immutable key used by relation feedback and commit fences."""

        state: list[tuple[object, ...]] = []
        for element_id, element in sorted(self.elements_map.items()):
            state.append(
                (
                    "element",
                    str(element_id),
                    str(getattr(element, "parent_id", "") or ""),
                    tuple(str(item) for item in getattr(element, "children_ids", ()) or ()),
                )
            )
        for feature_id in sorted(self.features_map):
            state.append(("feature", str(feature_id)))
        edge_objects = getattr(self.graph_manager, "edge_objects", None)
        if isinstance(edge_objects, dict):
            for edge_id, edge in sorted(edge_objects.items()):
                if not isinstance(edge, Edge):
                    continue
                state.append(
                    (
                        "edge",
                        str(edge_id),
                        getattr(edge.source.kind, "value", edge.source.kind),
                        edge.source.id,
                        getattr(edge.target.kind, "value", edge.target.kind),
                        edge.target.id,
                        edge.edge_type.value,
                    )
                )
        return hashlib.sha256(repr(state).encode("utf-8")).hexdigest()

    def preflight_create_edge(
        self,
        source: EdgeEndpoint,
        target: EdgeEndpoint,
        *,
        edge_type: EdgeType = EdgeType.ASSOCIATION,
        edge_id: str | None = None,
        expected_revision: str | None = None,
        operation: str = "create_edge",
    ) -> RelationPreflightResult:
        """Return a revision-fenced plan for feedback outside this call."""
        return self._preflight_create_edge(
            source, target, edge_type=edge_type, edge_id=edge_id,
            expected_revision=expected_revision, operation=operation,
            revision=self.revision,
        )

    def _preflight_create_edge(
        self,
        source: EdgeEndpoint,
        target: EdgeEndpoint,
        *,
        edge_type: EdgeType = EdgeType.ASSOCIATION,
        edge_id: str | None = None,
        expected_revision: str | None = None,
        operation: str = "create_edge",
        revision: str = "",
    ) -> RelationPreflightResult:
        """Validate create/reparent without mutating graph or hierarchy indexes."""

        def result(code: str, *, detach_edge_ids: tuple[str, ...] = ()) -> RelationPreflightResult:
            return RelationPreflightResult(
                operation=str(operation or "create_edge"),
                revision=revision,
                code=code,
                source=source if isinstance(source, EdgeEndpoint) else None,
                target=target if isinstance(target, EdgeEndpoint) else None,
                edge_type=edge_type if isinstance(edge_type, EdgeType) else None,
                edge_id=str(edge_id or ""),
                detach_edge_ids=detach_edge_ids,
            )

        if expected_revision is not None and expected_revision != revision:
            return result("stale_revision")
        if not isinstance(source, EdgeEndpoint) or not isinstance(target, EdgeEndpoint):
            return result("invalid_endpoint")
        if not isinstance(edge_type, EdgeType):
            return result("unsupported_type")
        if source == target:
            return result("same_endpoint")
        try:
            spec = relation_type_spec(edge_type)
        except (KeyError, ValueError):
            return result("unsupported_type")
        if not spec.allows(source.kind, target.kind):
            return result("endpoint_kinds_unsupported")
        for endpoint in (source, target):
            if str(getattr(endpoint.kind, "value", endpoint.kind)) == "dataset_model":
                continue
            source_map = (
                self.elements_map
                if endpoint.kind == SelectionSubjectKind.ELEMENT
                else self.features_map
            )
            if endpoint.id not in source_map:
                return result("endpoint_missing")
        if not self._feature_endpoints_allowed(
            source,
            target,
            operation="preflight_create_edge",
        ):
            return result("capability_disabled")

        normalized_edge_id = str(edge_id or "")
        existing_by_id = self._edge_by_id(normalized_edge_id)
        if existing_by_id is not None:
            return result(
                "already_exists"
                if (
                    existing_by_id.source == source
                    and existing_by_id.target == target
                    and existing_by_id.edge_type == edge_type
                )
                else "edge_id_conflict"
            )
        if self._semantic_edge_for(source, target, edge_type) is not None:
            return result("already_exists")

        refs = [source.ref, target.ref]
        detach_edge_ids: list[str] = []
        if edge_type == EdgeType.HIERARCHY:
            child = self.elements_map[target.id]
            old_parent_id = str(getattr(child, "parent_id", "") or "")
            if old_parent_id and old_parent_id != source.id:
                refs.append(("element", old_parent_id))
            for edge in self._hierarchy_edges_for(target.id):
                if edge.source.id != source.id:
                    detach_edge_ids.append(edge.id)
                    refs.append(("edge", edge.id))
            reverse = self._semantic_edge_for(
                EdgeEndpoint.element(target.id),
                EdgeEndpoint.element(source.id),
                EdgeType.HIERARCHY,
            )
            if reverse is not None:
                detach_edge_ids.append(reverse.id)
                refs.append(("edge", reverse.id))
            elif self._is_ancestor(target.id, source.id):
                return result("cycle")

        if not callable(getattr(self.graph_manager, "add_edge", None)):
            return result("storage_unavailable")
        if not self._allowed(refs, str(operation or "create_edge")):
            return result("mutation_blocked")
        return result("ok", detach_edge_ids=tuple(dict.fromkeys(detach_edge_ids)))

    def preflight_hierarchy_changes(
        self,
        changes: tuple[tuple[str, str, str], ...],
        *,
        expected_revision: str | None = None,
        operation: str = "hierarchy_batch",
    ) -> RelationPreflightResult:
        """Preflight a frozen parent graph as one RelationService decision."""

        revision = self.revision
        normalized = tuple(
            (str(child), str(previous or ""), str(target or ""))
            for child, previous, target in changes
        )

        def result(code: str) -> RelationPreflightResult:
            return RelationPreflightResult(
                operation=operation,
                revision=revision,
                code=code,
                edge_type=EdgeType.HIERARCHY,
                hierarchy_changes=normalized,
            )

        if expected_revision is not None and expected_revision != revision:
            return result("stale_revision")
        if len({child for child, _previous, _target in normalized}) != len(normalized):
            return result("duplicate_subject")
        refs: list[tuple[str, str]] = []
        hierarchy_edges_by_child = self._hierarchy_edges_by_child()
        final_parents = {
            element_id: str(element.parent_id or "")
            for element_id, element in self.elements_map.items()
        }
        for child_id, previous_id, target_id in normalized:
            child = self.elements_map.get(child_id)
            if child is None or str(child.parent_id or "") != previous_id:
                return result("stale_parent")
            if target_id and target_id not in self.elements_map:
                return result("endpoint_missing")
            if child_id == target_id:
                return result("cycle")
            final_parents[child_id] = target_id
            refs.append(("element", child_id))
            if previous_id:
                refs.append(("element", previous_id))
            if target_id:
                refs.append(("element", target_id))
            refs.extend(
                ("edge", edge.id)
                for edge in hierarchy_edges_by_child.get(child_id, ())
            )

        if self._parent_graph_has_cycle(final_parents):
            return result("cycle")
        if not self._allowed(refs, operation):
            return result("mutation_blocked")
        return result("ok")

    @staticmethod
    def _parent_graph_has_cycle(final_parents: Mapping[str, str]) -> bool:
        completed: set[str] = set()
        for element_id in final_parents:
            if element_id in completed:
                continue
            path: list[str] = []
            path_positions: dict[str, int] = {}
            current = element_id
            while current and current not in completed:
                if current in path_positions:
                    return True
                path_positions[current] = len(path)
                path.append(current)
                current = str(final_parents.get(current, "") or "")
            completed.update(path)
        return False

    def apply_hierarchy_changes(
        self,
        preflight: RelationPreflightResult,
        *,
        description: str = "",
        properties: Dict[str, object] | None = None,
    ) -> tuple[Edge, ...] | None:
        """Apply one preflighted hierarchy batch atomically."""

        if (
            not preflight.ok
            or preflight.edge_type != EdgeType.HIERARCHY
            or preflight.revision != self.revision
        ):
            return None
        snapshot = self._capture_hierarchy_batch_state(
            preflight.hierarchy_changes
        )
        try:
            hierarchy_edges_by_child = self._hierarchy_edges_by_child()
            for child_id, _previous_id, _target_id in preflight.hierarchy_changes:
                for edge in hierarchy_edges_by_child.get(child_id, ()):
                    self._clear_hierarchy_indexes(edge.source.id, edge.target.id)
                    edge_objects = getattr(self.graph_manager, "edge_objects", None)
                    if isinstance(edge_objects, dict):
                        edge_objects.pop(edge.id, None)
                    self._remove_graph_edge(edge.source.id, edge.target.id)
            created: list[Edge] = []
            target_depths = self._hierarchy_target_depths(
                preflight.hierarchy_changes
            )
            for child_id, _previous_id, target_id in sorted(
                preflight.hierarchy_changes,
                key=lambda change: target_depths.get(change[2], 0),
            ):
                if not target_id:
                    continue
                self._sync_hierarchy_indexes(target_id, child_id)
                edge = self.graph_manager.add_edge(
                    source=EdgeEndpoint.element(target_id),
                    target=EdgeEndpoint.element(child_id),
                    edge_type=EdgeType.HIERARCHY,
                    description=str(description or ""),
                    properties=dict(properties or {}),
                )
                if not isinstance(edge, Edge):
                    raise RuntimeError("graph manager rejected preflighted hierarchy batch")
                created.append(edge)
            return tuple(created)
        except Exception:
            self._restore_hierarchy_batch_state(snapshot)
            logger.exception("RelationService: hierarchy batch rolled back.")
            return None

    @staticmethod
    def _hierarchy_target_depths(
        changes: tuple[tuple[str, str, str], ...],
    ) -> dict[str, int]:
        targets = {child: target for child, _previous, target in changes}
        depths: dict[str, int] = {}

        def resolve(subject_id: str) -> int:
            cached = depths.get(subject_id)
            if cached is not None:
                return cached
            chain: list[str] = []
            current = str(subject_id or "")
            seen: set[str] = set()
            while current in targets and current not in depths:
                if current in seen:
                    return 0
                seen.add(current)
                chain.append(current)
                current = targets[current]
            depth = depths.get(current, 0)
            for item in reversed(chain):
                depth += 1
                depths[item] = depth
            return depths.get(subject_id, 0)

        for child_id in targets:
            resolve(child_id)
        return depths

    def _capture_hierarchy_batch_state(
        self,
        changes: tuple[tuple[str, str, str], ...],
    ) -> dict[str, object]:
        child_ids = {str(child_id or "") for child_id, _old, _new in changes}
        element_ids = set(child_ids)
        for _child_id, previous_id, target_id in changes:
            element_ids.update(
                item
                for item in (str(previous_id or ""), str(target_id or ""))
                if item
            )
        edge_objects = getattr(self.graph_manager, "edge_objects", None)
        graph = getattr(self.graph_manager, "graph", None)
        return {
            "child_ids": tuple(sorted(child_ids)),
            "elements": {
                element_id: (
                    str(element.parent_id or ""),
                    tuple(str(item) for item in element.children_ids or ()),
                )
                for element_id, element in self.elements_map.items()
                if element_id in element_ids
            },
            "edges": {
                edge_id: deepcopy(edge)
                for edge_id, edge in dict(edge_objects or {}).items()
                if isinstance(edge, Edge)
                and edge.edge_type == EdgeType.HIERARCHY
                and edge.target.id in child_ids
            },
            "graph_edges": tuple(
                (
                    str(source_id),
                    str(target_id),
                    deepcopy(dict(attributes or {})),
                )
                for source_id, target_id, attributes in (
                    graph.edges(data=True) if graph is not None else ()
                )
                if str(target_id or "") in child_ids
            ),
        }

    def _restore_hierarchy_batch_state(self, snapshot: dict[str, object]) -> None:
        for element_id, (parent_id, children_ids) in dict(
            snapshot.get("elements") or {}
        ).items():
            element = self.elements_map.get(element_id)
            if element is None:
                raise RuntimeError(
                    f"Hierarchy rollback element disappeared: {element_id}"
                )
            element.parent_id = str(parent_id or "") or None
            element.children_ids = list(children_ids)

        child_ids = set(snapshot.get("child_ids") or ())
        edge_objects = getattr(self.graph_manager, "edge_objects", None)
        if isinstance(edge_objects, dict):
            for edge_id, edge in tuple(edge_objects.items()):
                if (
                    isinstance(edge, Edge)
                    and edge.edge_type == EdgeType.HIERARCHY
                    and edge.target.id in child_ids
                ):
                    edge_objects.pop(edge_id, None)
            edge_objects.update(deepcopy(dict(snapshot.get("edges") or {})))

        graph = getattr(self.graph_manager, "graph", None)
        if graph is not None:
            for source_id, target_id in tuple(graph.edges()):
                if str(target_id or "") in child_ids:
                    graph.remove_edge(source_id, target_id)
            for source_id, target_id, attributes in tuple(
                snapshot.get("graph_edges") or ()
            ):
                graph.add_edge(
                    source_id,
                    target_id,
                    **deepcopy(dict(attributes or {})),
                )

    def add_edge_object(self, edge: Edge) -> Optional[Edge]:
        if not isinstance(edge, Edge):
            logger.error("RelationService: add_edge_object requires Edge.")
            return None
        return self.create_edge(
            edge.source,
            edge.target,
            edge_type=edge.edge_type,
            description=edge.description,
            edge_id=edge.id,
            properties=dict(edge.properties or {}),
        )

    def create_edge(
        self,
        source: EdgeEndpoint,
        target: EdgeEndpoint,
        *,
        edge_type: EdgeType = EdgeType.ASSOCIATION,
        description: str = "",
        edge_id: str | None = None,
        properties: Dict[str, object] | None = None,
    ) -> Optional[Edge]:
        properties = dict(properties or {})
        if edge_type == EdgeType.DATASET_MODEL:
            source, target, properties = canonical_dataset_model_endpoints(
                source, target, properties, self.elements_map
            )
        preflight = self._preflight_create_edge(
            source,
            target,
            edge_type=edge_type,
            edge_id=edge_id,
            operation="create_edge",
            # Unpublished, unguarded drafts have no callback/event boundary
            # between this validation and its commit. Interactive guards keep
            # the full revision fence; public preflights always carry one.
            revision=self.revision if self.mutation_guard is not None else "",
        )
        if not preflight.ok:
            logger.error(
                "RelationService: create preflight rejected code=%s source=%s target=%s type=%s",
                preflight.code,
                source,
                target,
                getattr(edge_type, "value", edge_type),
            )
            return None
        return self._apply_preflighted_create(
            preflight,
            description=str(description or ""),
            properties=properties,
        )

    def establish_hierarchy(
        self,
        parent_id: str,
        child_id: str,
        *,
        description: str = "",
        edge_id: str | None = None,
        properties: Dict[str, object] | None = None,
    ) -> Optional[Edge]:
        parent_id = str(parent_id or "").strip()
        child_id = str(child_id or "").strip()
        try:
            source = EdgeEndpoint.element(parent_id)
            target = EdgeEndpoint.element(child_id)
        except ValueError:
            logger.error(
                "RelationService: invalid hierarchy edge %s -> %s",
                parent_id,
                child_id,
            )
            return None
        preflight = self._preflight_create_edge(
            source,
            target,
            edge_type=EdgeType.HIERARCHY,
            edge_id=edge_id,
            operation="establish_hierarchy",
            revision=self.revision if self.mutation_guard is not None else "",
        )
        if not preflight.ok:
            logger.error(
                "RelationService: hierarchy preflight rejected code=%s parent=%s child=%s",
                preflight.code,
                parent_id,
                child_id,
            )
            return None
        return self._apply_preflighted_create(
            preflight,
            description=str(description or ""),
            properties=dict(properties or {}),
        )

    def _apply_preflighted_create(
        self,
        preflight: RelationPreflightResult,
        *,
        description: str,
        properties: Dict[str, object],
    ) -> Optional[Edge]:
        if not preflight.ok or (preflight.revision and preflight.revision != self.revision):
            logger.error("RelationService: stale or rejected create plan.")
            return None
        source = preflight.source
        target = preflight.target
        edge_type = preflight.edge_type
        if source is None or target is None or edge_type is None:
            return None
        validate_dataset_model_properties(edge_type, source, target, properties)

        if not preflight.edge_id:
            preflight = replace(preflight, edge_id=str(uuid4()))
        snapshot = self._capture_relation_state(preflight)
        try:
            if edge_type == EdgeType.HIERARCHY:
                child = self.elements_map[target.id]
                for detach_edge_id in preflight.detach_edge_ids:
                    detach_edge = self._edge_by_id(detach_edge_id)
                    if detach_edge is None:
                        raise RuntimeError("preflighted hierarchy detach edge is missing")
                    self._clear_hierarchy_indexes(
                        detach_edge.source.id,
                        detach_edge.target.id,
                    )
                    self._remove_hierarchy_edge(
                        detach_edge.source.id,
                        detach_edge.target.id,
                    )
                self._detach_from_parent(child, keep_parent_id=source.id)
                self._sync_hierarchy_indexes(source.id, target.id)

            add_edge = getattr(self.graph_manager, "add_edge", None)
            created = add_edge(
                source=source,
                target=target,
                edge_type=edge_type,
                description=description,
                edge_id=preflight.edge_id or None,
                properties=properties,
            )
            if not isinstance(created, Edge):
                raise RuntimeError("graph manager rejected preflighted relation")
            return created
        except Exception:
            self._restore_relation_state(snapshot)
            logger.exception("RelationService: atomic relation create rolled back.")
            return None

    def _capture_relation_state(self, preflight: RelationPreflightResult) -> dict[str, object]:
        """Save only the write set of a validated relation operation.

        Relations may contain large provenance payloads. Copying the entire
        graph for each edge makes loading and editing a large project quadratic.
        The plan identifies removals; hierarchy indexes also touch the old parent.
        """
        edge_objects = getattr(self.graph_manager, "edge_objects", None)
        graph = getattr(self.graph_manager, "graph", None)
        edge_ids = {preflight.edge_id, *preflight.detach_edge_ids}
        hierarchy_pairs = set()
        if preflight.edge_type == EdgeType.HIERARCHY:
            hierarchy_pairs.add((preflight.source.id, preflight.target.id))
            child = self.elements_map[preflight.target.id]
            if child.parent_id:
                hierarchy_pairs.add((child.parent_id, child.id))
        for edge_id in preflight.detach_edge_ids:
            edge = self._edge_by_id(edge_id)
            if edge is not None and edge.edge_type == EdgeType.HIERARCHY:
                hierarchy_pairs.add((edge.source.id, edge.target.id))
        # _remove_hierarchy_edge removes all stored hierarchy edges for a pair.
        for edge_id, edge in (edge_objects or {}).items():
            if edge.edge_type == EdgeType.HIERARCHY and (
                edge.source.id, edge.target.id
            ) in hierarchy_pairs:
                edge_ids.add(edge_id)
        element_ids = {identity for pair in hierarchy_pairs for identity in pair}
        return {
            "elements": {
                element_id: (
                    str(element.parent_id or ""),
                    tuple(str(item) for item in element.children_ids or ()),
                )
                for element_id in element_ids
                if (element := self.elements_map.get(element_id)) is not None
            },
            "edges": {
                edge_id: deepcopy((edge_objects or {}).get(edge_id))
                for edge_id in edge_ids
            },
            "graph": {
                pair: deepcopy(graph.get_edge_data(*pair))
                for pair in hierarchy_pairs
            } if graph is not None else {},
        }

    def _restore_relation_state(self, snapshot: dict[str, object]) -> None:
        element_state = dict(snapshot.get("elements") or {})
        for element_id, (parent_id, children_ids) in element_state.items():
            element = self.elements_map[element_id]
            element.parent_id = str(parent_id or "") or None
            element.children_ids = list(children_ids)

        edge_objects = getattr(self.graph_manager, "edge_objects", None)
        if isinstance(edge_objects, dict):
            for edge_id, edge in dict(snapshot.get("edges") or {}).items():
                edge_objects.pop(edge_id, None)
                if edge is not None:
                    edge_objects[edge_id] = edge

        graph = getattr(self.graph_manager, "graph", None)
        if graph is not None:
            for pair, attributes in dict(snapshot.get("graph") or {}).items():
                if graph.has_edge(*pair):
                    graph.remove_edge(*pair)
                if attributes is not None:
                    graph.add_edge(*pair, **attributes)

    def preflight_set_edge_type(
        self,
        edge_id: str,
        edge_type: EdgeType,
        *,
        expected_revision: str | None = None,
    ) -> RelationPreflightResult:
        edge = self._edge_by_id(edge_id)
        if edge is None:
            return RelationPreflightResult(
                operation="set_edge_type",
                revision=self.revision,
                code="edge_missing",
                edge_id=str(edge_id or ""),
                edge_type=edge_type if isinstance(edge_type, EdgeType) else None,
            )
        return self._preflight_transition(
            edge,
            source=edge.source,
            target=edge.target,
            edge_type=edge_type,
            operation="set_edge_type",
            expected_revision=expected_revision,
        )

    def preflight_repoint_edge_endpoint(
        self,
        edge_id: str,
        endpoint_role: str,
        new_endpoint: EdgeEndpoint,
        *,
        expected_revision: str | None = None,
    ) -> RelationPreflightResult:
        edge = self._edge_by_id(edge_id)
        if edge is None:
            return RelationPreflightResult(
                operation="repoint_edge_endpoint",
                revision=self.revision,
                code="edge_missing",
                edge_id=str(edge_id or ""),
            )
        role = str(endpoint_role or "").strip().lower()
        if role not in {"source", "target"} or not isinstance(
            new_endpoint,
            EdgeEndpoint,
        ):
            return RelationPreflightResult(
                operation="repoint_edge_endpoint",
                revision=self.revision,
                code="invalid_endpoint",
                source=edge.source,
                target=edge.target,
                edge_type=edge.edge_type,
                edge_id=edge.id,
            )
        return self._preflight_transition(
            edge,
            source=new_endpoint if role == "source" else edge.source,
            target=new_endpoint if role == "target" else edge.target,
            edge_type=edge.edge_type,
            operation="repoint_edge_endpoint",
            expected_revision=expected_revision,
        )

    def _preflight_transition(
        self,
        edge: Edge,
        *,
        source: EdgeEndpoint,
        target: EdgeEndpoint,
        edge_type: EdgeType,
        operation: str,
        expected_revision: str | None,
    ) -> RelationPreflightResult:
        revision = self.revision

        def result(code: str, detach_edge_ids: tuple[str, ...] = ()) -> RelationPreflightResult:
            return RelationPreflightResult(
                operation=operation,
                revision=revision,
                code=code,
                source=source,
                target=target,
                edge_type=edge_type if isinstance(edge_type, EdgeType) else None,
                edge_id=edge.id,
                detach_edge_ids=detach_edge_ids,
            )

        if expected_revision is not None and expected_revision != revision:
            return result("stale_revision")
        if not isinstance(edge_type, EdgeType):
            return result("unsupported_type")
        if source == edge.source and target == edge.target and edge_type == edge.edge_type:
            return result("no_change")
        try:
            spec = relation_type_spec(edge_type)
        except (KeyError, ValueError):
            return result("unsupported_type")
        if source == target:
            return result("same_endpoint")
        if not spec.allows(source.kind, target.kind):
            return result("endpoint_kinds_unsupported")
        for endpoint in (source, target):
            if str(getattr(endpoint.kind, "value", endpoint.kind)) == "dataset_model":
                continue
            source_map = (
                self.elements_map
                if endpoint.kind == SelectionSubjectKind.ELEMENT
                else self.features_map
            )
            if endpoint.id not in source_map:
                return result("endpoint_missing")
        if not self._feature_endpoints_allowed(source, target, operation=operation):
            return result("capability_disabled")
        if self._semantic_edge_for(
            source,
            target,
            edge_type,
            exclude_edge_id=edge.id,
        ) is not None:
            return result("already_exists")

        detach_edge_ids = [edge.id]
        refs = [("edge", edge.id), edge.source.ref, edge.target.ref, source.ref, target.ref]
        if edge_type == EdgeType.HIERARCHY:
            child = self.elements_map[target.id]
            old_parent_id = str(getattr(child, "parent_id", "") or "")
            if old_parent_id and old_parent_id != source.id:
                refs.append(("element", old_parent_id))
            for hierarchy_edge in self._hierarchy_edges_for(target.id):
                if hierarchy_edge.id != edge.id and hierarchy_edge.source.id != source.id:
                    detach_edge_ids.append(hierarchy_edge.id)
                    refs.append(("edge", hierarchy_edge.id))
            reverse = self._semantic_edge_for(
                EdgeEndpoint.element(target.id),
                EdgeEndpoint.element(source.id),
                EdgeType.HIERARCHY,
                exclude_edge_id=edge.id,
            )
            if reverse is not None:
                detach_edge_ids.append(reverse.id)
                refs.append(("edge", reverse.id))
            elif self._is_ancestor(target.id, source.id):
                return result("cycle")
        if not self._allowed(refs, operation):
            return result("mutation_blocked")
        return result("ok", tuple(dict.fromkeys(detach_edge_ids)))

    def _apply_preflighted_transition(
        self,
        preflight: RelationPreflightResult,
        *,
        description: str,
        properties: Dict[str, object],
    ) -> Optional[Edge]:
        if not preflight.ok or preflight.revision != self.revision:
            return None
        source = preflight.source
        target = preflight.target
        edge_type = preflight.edge_type
        if source is None or target is None or edge_type is None:
            return None
        validate_dataset_model_properties(edge_type, source, target, properties)
        snapshot = self._capture_relation_state(preflight)
        try:
            for detach_edge_id in preflight.detach_edge_ids:
                detach_edge = self._edge_by_id(detach_edge_id)
                if detach_edge is None:
                    raise RuntimeError("preflighted relation detach edge is missing")
                if detach_edge.edge_type == EdgeType.HIERARCHY:
                    self._clear_hierarchy_indexes(
                        detach_edge.source.id,
                        detach_edge.target.id,
                    )
                    self._remove_hierarchy_edge(
                        detach_edge.source.id,
                        detach_edge.target.id,
                    )
                else:
                    getattr(self.graph_manager, "edge_objects").pop(detach_edge.id, None)
            if edge_type == EdgeType.HIERARCHY:
                child = self.elements_map[target.id]
                self._detach_from_parent(child, keep_parent_id=source.id)
                self._sync_hierarchy_indexes(source.id, target.id)
            created = self.graph_manager.add_edge(
                source=source,
                target=target,
                edge_type=edge_type,
                description=description,
                edge_id=preflight.edge_id,
                properties=properties,
            )
            if not isinstance(created, Edge):
                raise RuntimeError("graph manager rejected preflighted transition")
            return created
        except Exception:
            self._restore_relation_state(snapshot)
            logger.exception("RelationService: atomic relation transition rolled back.")
            return None

    def set_edge_type(self, edge_id: str, edge_type: EdgeType, *, properties=None) -> Optional[Edge]:
        edge = self._edge_by_id(edge_id)
        if edge is None:
            return None
        effective_properties = dict(edge.properties or {}) if properties is None else dict(properties)
        source, target = edge.source, edge.target
        try:
            if edge_type == EdgeType.DATASET_MODEL:
                source, target, effective_properties = canonical_dataset_model_endpoints(
                    source, target, effective_properties, self.elements_map
                )
                validate_dataset_model_properties(
                    edge_type, source, target, effective_properties
                )
        except ValueError:
            return None
        preflight = self._preflight_transition(
            edge,
            source=source,
            target=target,
            edge_type=edge_type,
            operation="set_edge_type",
            expected_revision=None,
        )
        if preflight.code == "no_change":
            if properties is None or edge is None or properties == edge.properties:
                return edge
            if not self._feature_relation_mutation_allowed(edge, "set_edge_type") or not self._allowed(
                [("edge", edge.id), edge.source.ref, edge.target.ref], "set_edge_type"
            ):
                return None
            preflight = replace(preflight, code="ok", detach_edge_ids=(edge.id,))
        if edge is None or not preflight.ok:
            logger.error(
                "RelationService: set_edge_type preflight rejected edge=%s code=%s",
                edge_id,
                preflight.code,
            )
            return None
        return self._apply_preflighted_transition(
            preflight,
            description=edge.description,
            properties=effective_properties,
        )

    def update_edge_description(self, edge_id: str, description: str) -> Optional[Edge]:
        edge = self._edge_by_id(edge_id)
        if not edge:
            logger.error("RelationService: edge not found: %s", edge_id)
            return None
        if not self._feature_relation_mutation_allowed(
            edge,
            "update_edge_description",
        ):
            return None
        if not self._allowed([("edge", edge.id)], "update_edge_description"):
            return None
        edge.description = str(description or "")
        add_edge_object = getattr(self.graph_manager, "add_edge_object", None)
        if callable(add_edge_object):
            return add_edge_object(edge)
        return edge

    def repoint_edge_endpoint(
        self,
        edge_id: str,
        endpoint_role: str,
        new_endpoint: EdgeEndpoint,
        *,
        edge_type: EdgeType | None = None,
        properties=None,
    ) -> Optional[Edge]:
        endpoint_role = str(endpoint_role or "").strip().lower()
        edge = self._edge_by_id(edge_id)
        if edge is None or endpoint_role not in {"source", "target"} or not isinstance(new_endpoint, EdgeEndpoint):
            return None
        effective_edge_type = edge.edge_type if edge_type is None else edge_type
        effective_properties = dict(edge.properties or {}) if properties is None else dict(properties)
        source = new_endpoint if endpoint_role == "source" else edge.source
        target = new_endpoint if endpoint_role == "target" else edge.target
        try:
            if effective_edge_type == EdgeType.DATASET_MODEL:
                source, target, effective_properties = canonical_dataset_model_endpoints(
                    source, target, effective_properties, self.elements_map
                )
                validate_dataset_model_properties(
                    effective_edge_type, source, target, effective_properties
                )
        except ValueError:
            return None
        preflight = self._preflight_transition(
            edge,
            source=source,
            target=target,
            edge_type=effective_edge_type,
            operation="repoint_edge_endpoint",
            expected_revision=None,
        )
        if preflight.code == "no_change":
            if properties is None or edge is None or properties == edge.properties:
                return edge
            if not self._feature_relation_mutation_allowed(edge, "repoint_edge_endpoint") or not self._allowed(
                [("edge", edge.id), edge.source.ref, edge.target.ref], "repoint_edge_endpoint"
            ):
                return None
            preflight = replace(preflight, code="ok", detach_edge_ids=(edge.id,))
        if edge is None or not preflight.ok:
            logger.error(
                "RelationService: repoint preflight rejected edge=%s code=%s",
                edge_id,
                preflight.code,
            )
            return None
        return self._apply_preflighted_transition(
            preflight,
            description=edge.description,
            properties=effective_properties,
        )

    def remove_edge(self, edge_id: str) -> Optional[Edge]:
        edge = self._edge_by_id(edge_id)
        if not edge:
            logger.error("RelationService: edge not found: %s", edge_id)
            return None
        if not self._feature_relation_mutation_allowed(edge, "remove_edge"):
            return None
        refs = [("edge", edge.id)]
        if edge.edge_type == EdgeType.HIERARCHY:
            refs.extend([edge.source.ref, edge.target.ref])
        if not self._allowed(refs, "remove_edge"):
            return None
        if edge.edge_type == EdgeType.HIERARCHY:
            self._clear_hierarchy_indexes(edge.source.id, edge.target.id)
            self._remove_graph_edge(edge.source.id, edge.target.id)
        edge_objects = getattr(self.graph_manager, "edge_objects", None)
        if isinstance(edge_objects, dict):
            edge_objects.pop(edge.id, None)
        return edge

    def detach_hierarchy(self, parent_id: str, child_id: str) -> bool:
        parent_id = str(parent_id or "").strip()
        child_id = str(child_id or "").strip()
        child = self.elements_map.get(child_id)
        if not parent_id or not child:
            logger.error("RelationService: invalid hierarchy detach %s -> %s", parent_id, child_id)
            return False
        refs = [("element", parent_id), ("element", child_id)]
        refs.extend(
            ("edge", edge.id)
            for edge in self._hierarchy_edges_for(child_id)
            if edge.source.id == parent_id
        )
        if not self._allowed(refs, "detach_hierarchy"):
            return False
        self._clear_hierarchy_indexes(parent_id, child_id)
        self._remove_hierarchy_edge(parent_id, child_id)
        return True

    def _feature_relation_mutation_allowed(
        self,
        edge: Edge,
        operation: str,
    ) -> bool:
        return self._feature_endpoints_allowed(
            edge.source,
            edge.target,
            operation=operation,
        )

    def _feature_endpoints_allowed(
        self,
        source: EdgeEndpoint,
        target: EdgeEndpoint,
        *,
        operation: str,
    ) -> bool:
        if not any(
            endpoint.kind == SelectionSubjectKind.FEATURE
            for endpoint in (source, target)
        ):
            return True
        if self.feature_profile_owner is None:
            return True
        profile = feature_profile_for_owner(
            self.feature_profile_owner,
            context=f"RelationService.{operation}",
        )
        if profile.allows(SelectorCapability.FEATURE_RELATE):
            return True
        logger.error(
            "Feature relation mutation is disabled: operation=%s mode=%s "
            "source=%s target=%s.",
            operation,
            profile.mode.value,
            source,
            target,
        )
        return False

    def _edge_by_id(self, edge_id: str) -> Optional[Edge]:
        edge_objects = getattr(self.graph_manager, "edge_objects", None)
        if not isinstance(edge_objects, dict):
            return None
        edge = edge_objects.get(str(edge_id or ""))
        return edge if isinstance(edge, Edge) else None

    def _semantic_edge_for(
        self,
        source: EdgeEndpoint,
        target: EdgeEndpoint,
        edge_type: EdgeType,
        *,
        exclude_edge_id: str | None = None,
    ) -> Optional[Edge]:
        edge_objects = getattr(self.graph_manager, "edge_objects", None)
        if not isinstance(edge_objects, dict):
            return None
        excluded = str(exclude_edge_id or "")
        for candidate in edge_objects.values():
            if not isinstance(candidate, Edge) or candidate.id == excluded:
                continue
            if (
                candidate.source == source
                and candidate.target == target
                and candidate.edge_type == edge_type
            ):
                return candidate
        return None

    def _hierarchy_edges_for(self, child_id: str) -> list[Edge]:
        edge_objects = getattr(self.graph_manager, "edge_objects", None)
        if not isinstance(edge_objects, dict):
            return []
        target = EdgeEndpoint.element(child_id)
        return [
            edge
            for edge in edge_objects.values()
            if isinstance(edge, Edge)
            and edge.edge_type == EdgeType.HIERARCHY
            and edge.target == target
        ]

    def _hierarchy_edges_by_child(self) -> dict[str, tuple[Edge, ...]]:
        edge_objects = getattr(self.graph_manager, "edge_objects", None)
        if not isinstance(edge_objects, dict):
            return {}
        indexed: dict[str, list[Edge]] = {}
        for edge in edge_objects.values():
            if not isinstance(edge, Edge) or edge.edge_type != EdgeType.HIERARCHY:
                continue
            indexed.setdefault(edge.target.id, []).append(edge)
        return {
            child_id: tuple(edges)
            for child_id, edges in indexed.items()
        }

    def _allowed(self, refs: list[tuple[str, object]], operation: str) -> bool:
        normalized = [
            (kind, str(object_id or "").strip())
            for kind, object_id in refs
            if str(object_id or "").strip()
        ]
        if self.mutation_guard is None:
            if self.allow_unguarded_mutation:
                return True
            logger.error("RelationService: mutation guard missing; operation blocked: %s", operation)
            return False
        try:
            return bool(self.mutation_guard(normalized, operation=operation))
        except Exception:
            logger.exception("RelationService: mutation guard failed; operation blocked: %s", operation)
            return False

    def _is_ancestor(self, ancestor_id: str, child_id: str) -> bool:
        current = self.elements_map.get(str(child_id or ""))
        seen: set[str] = set()
        while current and current.parent_id:
            parent_id = str(current.parent_id)
            if parent_id in seen or parent_id == ancestor_id:
                return True
            seen.add(parent_id)
            current = self.elements_map.get(parent_id)
        return False

    def _detach_from_parent(self, child: ScreenElement, *, keep_parent_id: str | None = None) -> None:
        old_parent_id = str(child.parent_id or "")
        if not old_parent_id or old_parent_id == str(keep_parent_id or ""):
            return
        self._clear_hierarchy_indexes(old_parent_id, child.id)
        self._remove_hierarchy_edge(old_parent_id, child.id)

    def _sync_hierarchy_indexes(self, parent_id: str, child_id: str) -> None:
        parent = self.elements_map.get(str(parent_id or ""))
        child = self.elements_map.get(str(child_id or ""))
        if not parent or not child:
            return
        if child.id not in parent.children_ids:
            parent.children_ids.append(child.id)
        child.parent_id = parent.id

    def _clear_hierarchy_indexes(self, parent_id: str, child_id: str) -> None:
        parent = self.elements_map.get(str(parent_id or ""))
        child = self.elements_map.get(str(child_id or ""))
        if parent and child_id in parent.children_ids:
            parent.children_ids.remove(child_id)
        if child and child.parent_id == parent_id:
            child.parent_id = None

    def _remove_hierarchy_edge(self, parent_id: str, child_id: str) -> None:
        edge_objects = getattr(self.graph_manager, "edge_objects", None)
        if isinstance(edge_objects, dict):
            for edge_id, edge in list(edge_objects.items()):
                if (
                    isinstance(edge, Edge)
                    and edge.source == EdgeEndpoint.element(parent_id)
                    and edge.target == EdgeEndpoint.element(child_id)
                    and edge.edge_type == EdgeType.HIERARCHY
                ):
                    edge_objects.pop(edge_id, None)
        self._remove_graph_edge(parent_id, child_id)

    def _remove_graph_edge(self, source_id: str, target_id: str) -> None:
        graph = getattr(self.graph_manager, "graph", None)
        try:
            if graph is not None and graph.has_edge(source_id, target_id):
                graph.remove_edge(source_id, target_id)
        except Exception:
            logger.exception("RelationService: could not remove hierarchy graph edge")
