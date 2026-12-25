"""Inspector projections; Canvas objects and relationship identities stay canonical."""

from dataclasses import dataclass

from screen_selector.selector.application.code_navigation_projection import (
    dataset_binding_value,
    dataset_key_value,
    is_dataset_area_value,
)
from screen_selector.selector.domain.dataset_relations import visual_endpoint
from screen_selector.selector.domain.models import Edge


@dataclass(frozen=True)
class DatasetReference:
    key: str
    name: str
    dataset_id: str = ""

    @property
    def node_id(self):
        return f"dataset:{self.key}"


@dataclass(frozen=True)
class DatasetConnection:
    edge_id: str
    source: str
    target: str
    edge_type: str
    subject_id: str
    dataset_key: str
    area_id: str


@dataclass(frozen=True)
class InspectorObjects:
    elements: dict
    features: dict
    edges: dict
    dataset_areas: dict
    dataset_features: dict
    datasets: dict[str, DatasetReference]
    connections: tuple[DatasetConnection, ...]


def area_dataset_key(element):
    return dataset_key_value(element)


def inspector_objects(elements, features=None, edges=None) -> InspectorObjects:
    elements, features, edges = (
        dict(elements or {}),
        dict(features or {}),
        dict(edges or {}),
    )
    areas = {
        key: value for key, value in elements.items() if is_dataset_area_value(value)
    }
    ordinary = {key: value for key, value in elements.items() if key not in areas}
    dataset_features = {
        key: value
        for key, value in features.items()
        if getattr(value, "owner_element_id", None) in areas
    }
    ordinary_features = {
        key: value for key, value in features.items() if key not in dataset_features
    }
    subjects = ordinary.keys() | ordinary_features.keys()
    datasets = {}
    for area in areas.values():
        binding = dataset_binding_value(area)
        key = area_dataset_key(area)
        datasets[key] = DatasetReference(
            key,
            binding["name"] if binding else "",
            binding["dataset_id"] if binding else "",
        )
    ordinary_edges = {}
    connections = []
    for edge_id, edge in edges.items():
        if not isinstance(edge, Edge):
            # Serialized ordinary graphs remain supported by the existing builder.
            ordinary_edges[edge_id] = edge
            continue
        kind = edge.edge_type.value
        snapshots = (
            edge.properties.get("dataset_model", {}).get("endpoints", {})
            if kind == "dataset_model"
            else {}
        )
        endpoint_refs = {}
        for role, endpoint in (("source", edge.source), ("target", edge.target)):
            binding = snapshots.get(role)
            area = areas.get(endpoint.id)
            if area is None and endpoint.id in dataset_features:
                area = areas.get(dataset_features[endpoint.id].owner_element_id)
            if binding:
                key = binding["dataset_id"]
                # Resolve identity from the relation, even after its anchor is rebound.
                datasets.setdefault(key, DatasetReference(key, binding["name"], key))
                anchor = visual_endpoint(edge, role, elements, features)
                endpoint_refs[role] = (key, anchor.id if anchor is not None else "")
            elif area is not None:
                endpoint_refs[role] = (area_dataset_key(area), area.id)
        if not endpoint_refs:
            if edge.source.id in subjects and edge.target.id in subjects:
                ordinary_edges[edge_id] = edge
            continue
        for role, (key, area_id) in endpoint_refs.items():
            other = edge.target if role == "source" else edge.source
            if (
                other.id not in subjects
                or ("target" if role == "source" else "source") in endpoint_refs
            ):
                continue
            node_id = datasets[key].node_id
            connections.append(
                DatasetConnection(
                    edge_id,
                    node_id if role == "source" else other.id,
                    other.id if role == "source" else node_id,
                    kind,
                    other.id,
                    key,
                    area_id,
                )
            )
    return InspectorObjects(
        ordinary,
        ordinary_features,
        ordinary_edges,
        areas,
        dataset_features,
        datasets,
        tuple(connections),
    )
