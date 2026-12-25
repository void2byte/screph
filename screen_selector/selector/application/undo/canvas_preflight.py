"""Detached, copy-on-write Canvas state for preparation of a history path.

Capture functions can read this projection like their live controller. Staging
only replaces touched values: it never calls the controller, graph mutators,
signals, or persistence. Unrelated payloads are neither cloned nor modified.
"""

from collections.abc import Mapping, Set
from copy import copy, deepcopy
from types import SimpleNamespace

from screen_selector.selector.domain.models import Edge, EdgeEndpoint, EdgeType
from .project_command import TransitionPreparationError


_MISSING = object()
_MAPPINGS = {
    "elements_cache", "features_cache", "feature_matches_cache",
    "feature_matches_map", "markup_groups_cache", "edges_map",
}
_FLAGS = {
    "hidden_element_ids", "hidden_feature_ids", "hidden_edge_ids",
    "locked_canvas_objects",
}


class _OverlayMapping(Mapping):
    def __init__(self, base):
        self._base = base
        self._changes = {}

    def __getitem__(self, key):
        value = self._changes.get(key, _MISSING)
        if key not in self._changes:
            return self._base[key]
        if value is _MISSING:
            raise KeyError(key)
        return value

    def __iter__(self):
        for key in self._base:
            if self._changes.get(key) is not _MISSING:
                yield key
        for key, value in self._changes.items():
            if key not in self._base and value is not _MISSING:
                yield key

    def __len__(self):
        return sum(1 for _ in self)

    def replace(self, key, value, *, clone=True):
        self._changes[key] = deepcopy(value) if clone else value

    def discard(self, key):
        self._changes[key] = _MISSING


class _OverlaySet(Set):
    def __init__(self, base):
        self._base = base
        self._changes = {}

    def __contains__(self, value):
        return self._changes.get(value, value in self._base)

    def __iter__(self):
        yield from (value for value in self._base if self._changes.get(value, True))
        yield from (
            value for value, present in self._changes.items()
            if present and value not in self._base
        )

    def __len__(self):
        return sum(1 for _ in self)

    def replace(self, members, present):
        selected = set(present)
        for member in members:
            self._changes[member] = member in selected


class _GraphEdges(Mapping):
    def __init__(self, graph):
        self._graph = graph

    def __iter__(self):
        return iter(self._graph.edges())

    def __len__(self):
        return self._graph.number_of_edges()

    def __getitem__(self, key):
        return self._graph.edges[key]


class _ProjectedGraph:
    def __init__(self, nodes, edges):
        self.nodes = _OverlayMapping(nodes)
        self._edges = _OverlayMapping(edges)

    def has_node(self, key):
        return key in self.nodes

    def edges(self, data=False):
        for (source, target), attrs in self._edges.items():
            yield (source, target, attrs) if data else (source, target)


class CanvasPreflightState:
    def __init__(self, controller):
        self._controller = controller
        self._values = {}
        manager = getattr(controller, "graph_manager", None)
        graph = getattr(manager, "graph", None)
        self.graph_manager = SimpleNamespace(
            graph=(
                _ProjectedGraph(graph.nodes, _GraphEdges(graph))
                if graph is not None else None
            ),
            edge_objects=self._overlay(getattr(manager, "edge_objects", None)),
        )

    @staticmethod
    def _overlay(value):
        return _OverlayMapping(value) if isinstance(value, Mapping) else value

    def __getattr__(self, name):
        if name not in self._values:
            value = getattr(self._controller, name)
            if name in _MAPPINGS:
                value = self._overlay(value)
            elif name in _FLAGS and isinstance(value, Set):
                value = _OverlaySet(value)
            self._values[name] = value
        return self._values[name]

    def project_canvas_layer_state(self):
        if "canvas_layer_state" not in self._values:
            getter = getattr(self._controller, "project_canvas_layer_state", None)
            if not callable(getter):
                raise TransitionPreparationError("Canvas layer participant is unavailable")
            self._values["canvas_layer_state"] = deepcopy(getter())
        return self._values["canvas_layer_state"]

    def stage_layer(self, state):
        self._values["canvas_layer_state"] = deepcopy(state)

    def stage_selection(self, state):
        self._values["selection_subject"] = deepcopy(state.selection_subject)

    def stage_geometry(self, states):
        for element_id, snapshot in states.items():
            element = copy(self.elements_cache[element_id])
            # ScreenElement.geometry_revision writes through its properties
            # mapping. A shallow element copy alone would mutate the document.
            if isinstance(getattr(element, "properties", None), Mapping):
                element.properties = dict(element.properties)
            snapshot.restore(element)
            self.elements_cache.replace(element_id, element, clone=False)

    def stage_elements(self, states):
        for element_id, state in states.items():
            self.elements_cache.replace(element_id, state.element)
            graph = self.graph_manager.graph
            if graph is not None:
                graph.nodes.replace(element_id, state.node_attributes)

    def stage_features(self, states):
        for feature_id, state in states.items():
            self.features_cache.replace(feature_id, state.feature)

    def stage_flags(self, state):
        getattr(self, state.attribute).replace(state.members, state.present)

    def stage_mapping(self, state):
        targets = [getattr(self, state.attribute)]
        if state.attribute == "edges_map":
            targets.append(self.graph_manager.edge_objects)
        for target in targets:
            if isinstance(target, _OverlayMapping):
                if state.value is None:
                    target.discard(state.item_id)
                else:
                    target.replace(state.item_id, state.value)
        if state.operation_history is not None:
            self._values["feature_operation_history"] = deepcopy(state.operation_history)

    def stage_feature_presence(self, state):
        feature_id = state.feature_id
        if state.feature is None:
            self.features_cache.discard(feature_id)
        else:
            self.features_cache.replace(feature_id, state.feature)
        matches = getattr(self, "feature_matches_cache", None)
        if not isinstance(matches, Mapping):
            matches = getattr(self, "feature_matches_map", None)
        if isinstance(matches, _OverlayMapping):
            for match_id, match in tuple(matches.items()):
                if str(getattr(match, "feature_id", "") or "") == feature_id:
                    matches.discard(match_id)
            for match_id, match in state.matches:
                matches.replace(match_id, match)
        hidden = getattr(self, "hidden_feature_ids", None)
        if isinstance(hidden, _OverlaySet):
            hidden.replace((feature_id,), (feature_id,) if state.hidden else ())
        locked = getattr(self, "locked_canvas_objects", None)
        if isinstance(locked, _OverlaySet):
            old_keys = tuple(key for key in locked if _is_feature_key(key, feature_id))
            locked.replace((*old_keys, *state.locked_keys), state.locked_keys)
        self._values["feature_operation_history"] = deepcopy(state.operation_history)

    def _edit_element(self, element_id, **changes):
        element = copy(self.elements_cache[element_id])
        for name, value in changes.items():
            setattr(element, name, value)
        self.elements_cache.replace(element_id, element, clone=False)

    def stage_element_presence(self, element_id, presence):
        graph = self.graph_manager.graph
        if presence is not None:
            parent_id = getattr(presence.element, "parent_id", None)
            required = set(getattr(presence.element, "children_ids", ()))
            if parent_id:
                required.add(parent_id)
            required.update(
                node for source, target, _attrs in presence.graph_edges
                for node in (source, target) if node != element_id
            )
            if any(node not in self.elements_cache or not graph.has_node(node) for node in required):
                raise TransitionPreparationError("Canvas element hierarchy endpoint is missing")
        if presence is None:
            element = self.elements_cache[element_id]
            parent_id = getattr(element, "parent_id", None)
            if parent_id and parent_id in self.elements_cache:
                parent = self.elements_cache[parent_id]
                self._edit_element(parent_id, children_ids=[
                    item for item in parent.children_ids if item != element_id
                ])
            for source, target in tuple(graph.edges()):
                if source == element_id and target in self.elements_cache:
                    self._edit_element(target, parent_id=None)
                if source == element_id or target == element_id:
                    graph._edges.discard((source, target))
            for edge_id, edge in tuple(self.graph_manager.edge_objects.items()):
                if any(
                    getattr(edge, endpoint, None) == EdgeEndpoint.element(element_id)
                    for endpoint in ("source", "target")
                ):
                    self.graph_manager.edge_objects.discard(edge_id)
                    edges = getattr(self, "edges_map", None)
                    if isinstance(edges, _OverlayMapping):
                        edges.discard(edge_id)
            self.elements_cache.discard(element_id)
            graph.nodes.discard(element_id)
            return
        self.elements_cache.replace(element_id, presence.element)
        graph.nodes.replace(element_id, presence.node_attributes)
        parent_id = getattr(presence.element, "parent_id", None)
        if parent_id and parent_id in self.elements_cache:
            parent = self.elements_cache[parent_id]
            children = [item for item in parent.children_ids if item != element_id]
            children.insert(presence.sibling_index, element_id)
            self._edit_element(parent_id, children_ids=children)
        for child_id in getattr(presence.element, "children_ids", ()):
            self._edit_element(str(child_id), parent_id=element_id)
        for edge_id, edge in presence.edge_objects:
            self.graph_manager.edge_objects.replace(edge_id, edge)
            edges = getattr(self, "edges_map", None)
            if isinstance(edges, _OverlayMapping):
                edges.replace(edge_id, edge)
        for source, target, attrs in presence.graph_edges:
            graph._edges.replace((source, target), attrs)

    def stage_membership(self, state):
        graph = self.graph_manager.graph
        if any(
            not graph.has_node(source) or not graph.has_node(target)
            for source, target, _attrs in state.graph_edges
        ):
            raise TransitionPreparationError("Selection Area hierarchy endpoint is missing")
        for item in state.elements:
            self._edit_element(
                item.element_id, parent_id=item.parent_id or None,
                children_ids=list(item.children_ids),
            )
        for item in state.features:
            feature = deepcopy(self.features_cache[item.feature_id])
            feature.owner_element_id = item.owner_element_id
            properties = dict(getattr(feature, "properties", {}) or {})
            if item.owner_assignment_present:
                properties["owner_assignment"] = item.owner_assignment
            else:
                properties.pop("owner_assignment", None)
            feature.properties, feature.updated_at = properties, item.updated_at
            self.features_cache.replace(item.feature_id, feature)
        children = set(state.hierarchy_child_ids)
        for edges in (self.graph_manager.edge_objects, getattr(self, "edges_map", None)):
            if not isinstance(edges, _OverlayMapping):
                continue
            for edge_id, edge in tuple(edges.items()):
                if (isinstance(edge, Edge) and edge.edge_type == EdgeType.HIERARCHY
                        and str(edge.target.id or "") in children):
                    edges.discard(edge_id)
            for edge_id, edge in state.hierarchy_edges:
                edges.replace(edge_id, edge)
        for source, target in tuple(graph.edges()):
            if str(target or "") in children:
                graph._edges.discard((source, target))
        for source, target, attrs in state.graph_edges:
            graph._edges.replace((source, target), attrs)

    def stage_snapshot(self, state):
        for name, key in (
            ("elements_cache", "elements"), ("features_cache", "features"),
            ("feature_matches_cache", "feature_matches"),
            ("markup_groups_cache", "markup_groups"), ("edges_map", "edges"),
        ):
            self._values[name] = _OverlayMapping(state[key])
        for name in _FLAGS:
            self._values[name] = _OverlaySet(state[name])
        self.graph_manager.edge_objects = _OverlayMapping(state["edges"])
        self.graph_manager.graph = _ProjectedGraph(
            state["graph_nodes"],
            {(source, target): attrs for source, target, attrs in state["graph_edges"]},
        )
        self.stage_layer(state["canvas_layer_state"])
        self._values["feature_operation_history"] = state["feature_operation_history"]


def _is_feature_key(key, feature_id):
    return (
        isinstance(key, tuple) and len(key) == 2
        and str(getattr(key[0], "value", key[0]) or "") == "feature"
        and str(key[1] or "") == feature_id
    )
