"""Serialization: relations and groups."""

from __future__ import annotations

import uuid
from typing import Any, Dict

from screen_selector.selector.domain.markup_groups import MarkupGroup, MarkupGroupMember
from screen_selector.selector.domain.models import Edge, EdgeEndpoint, EdgeType
from screen_selector.selector.domain.semantic_command_audit import (
    compact_properties_for_project,
)


def edge_to_dict(edge: Edge) -> Dict[str, Any]:
    from screen_selector.selector.domain.dataset_relations import (
        validate_dataset_model_properties,
    )

    validate_dataset_model_properties(
        edge.edge_type, edge.source, edge.target, edge.properties
    )
    return edge_data(edge)


def edge_data(edge: Edge) -> Dict[str, Any]:
    """The saved fields of a relation, without the checks of saving."""
    data = {
        "id": edge.id,
        "source": {"kind": getattr(edge.source.kind, "value", edge.source.kind), "id": edge.source.id},
        "target": {"kind": getattr(edge.target.kind, "value", edge.target.kind), "id": edge.target.id},
        "edge_type": edge.edge_type.value,
        "description": edge.description,
    }
    properties = compact_properties_for_project(edge.properties)
    if properties:
        data["properties"] = properties
    return data


def markup_group_member_to_dict(member: MarkupGroupMember) -> Dict[str, Any]:
    data: Dict[str, Any] = {
        "target_kind": member.target_kind.value,
        "target_ref": member.target_ref,
        "role": member.role,
    }
    if member.sequence_index is not None:
        data["sequence_index"] = member.sequence_index
    properties = compact_properties_for_project(member.properties)
    if properties:
        data["properties"] = properties
    return data


def markup_group_member_from_dict(data: Dict[str, Any]) -> MarkupGroupMember:
    if not isinstance(data, dict):
        raise ValueError("Markup group member payload must be an object.")
    return MarkupGroupMember(
        target_kind=str(data.get("target_kind") or ""),
        target_ref=str(data.get("target_ref") or ""),
        role=str(data.get("role") or "member"),
        sequence_index=data.get("sequence_index"),
        properties=dict(data.get("properties", {}) or {}),
    )


def markup_group_to_dict(group: MarkupGroup) -> Dict[str, Any]:
    if not isinstance(group, MarkupGroup):
        raise TypeError("markup_group_to_dict requires MarkupGroup.")
    data: Dict[str, Any] = {
        "id": group.id,
        "name": group.name,
        "group_kind": group.group_kind,
        "members": [markup_group_member_to_dict(item) for item in group.members],
    }
    for key, value in (
        ("description_human", group.description_human),
        ("type_namespace", group.type_namespace),
        ("type_catalog_id", group.type_catalog_id),
        ("type_id", group.type_id),
    ):
        if value:
            data[key] = value
    properties = compact_properties_for_project(group.properties)
    if properties:
        data["properties"] = properties
    return data


def markup_group_from_dict(data: Dict[str, Any]) -> MarkupGroup:
    if not isinstance(data, dict):
        raise ValueError("Markup group payload must be an object.")
    members = data.get("members")
    if not isinstance(members, list):
        raise ValueError("Markup group members must be an array.")
    return MarkupGroup(
        id=str(data.get("id") or ""),
        name=str(data.get("name") or ""),
        group_kind=str(data.get("group_kind") or "collection"),
        members=tuple(markup_group_member_from_dict(item) for item in members),
        description_human=str(data.get("description_human") or ""),
        type_namespace=str(data.get("type_namespace") or ""),
        type_catalog_id=str(data.get("type_catalog_id") or ""),
        type_id=str(data.get("type_id") or ""),
        properties=dict(data.get("properties", {}) or {}),
    )


def edge_from_dict(data: Dict[str, Any]) -> Edge:
    if "source_element_id" in data or "target_element_id" in data:
        raise ValueError(
            "Legacy edge endpoints are unsupported; use source/target objects."
        )
    source = data.get("source")
    target = data.get("target")
    if not isinstance(source, dict) or not isinstance(target, dict):
        raise ValueError("Edge source and target must be objects.")
    edge = Edge(
        id=data.get("id", str(uuid.uuid4())),
        source=EdgeEndpoint(kind=source.get("kind", ""), id=source.get("id", "")),
        target=EdgeEndpoint(kind=target.get("kind", ""), id=target.get("id", "")),
        edge_type=EdgeType.from_string(str(data["edge_type"])),
        description=data.get("description", ""),
        properties=data.get("properties", {}),
    )
    from screen_selector.selector.domain.dataset_relations import (
        validate_dataset_model_properties,
    )

    validate_dataset_model_properties(
        edge.edge_type, edge.source, edge.target, edge.properties
    )
    return edge
