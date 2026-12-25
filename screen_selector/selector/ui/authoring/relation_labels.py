"""Relation endpoint labels shared by Canvas menus and the inspector."""

from collections.abc import Mapping

from PySide6.QtCore import QCoreApplication

from screen_selector.selector.domain.dataset_relations import logical_binding
from screen_selector.selector.domain.features import ImagePrimitiveFeature
from screen_selector.selector.domain.models import (
    Edge,
    EdgeEndpoint,
    EdgeEndpointKind,
    ScreenElement,
)


def format_edge_endpoint(
    endpoint: EdgeEndpoint,
    *,
    elements: Mapping[str, ScreenElement],
    features: Mapping[str, ImagePrimitiveFeature],
    edges: Mapping[str, Edge],
) -> str:
    if endpoint.kind == EdgeEndpointKind.DATASET_MODEL:
        binding = next(
            (
                binding
                for edge in edges.values()
                for role in ("source", "target")
                if getattr(edge, role) == endpoint
                if (binding := logical_binding(edge, role)) is not None
            ),
            None,
        )
        name = binding["name"] if binding is not None else endpoint.id
        label = QCoreApplication.translate("CanvasAuthoring", "Датасет · будущая модель")
        return f"{label}: {name}"
    if endpoint.kind == EdgeEndpointKind.FEATURE:
        feature = features.get(endpoint.id)
        if feature is None:
            return f"feature:{endpoint.id} [missing]"
        return f"feature:{endpoint.id}: {feature.display_name}"
    element = elements.get(endpoint.id)
    if element is None:
        return f"element:{endpoint.id} [missing]"
    label = str(element.name or "").strip()
    element_type = getattr(element.element_type, "value", str(element.element_type))
    if label:
        return f"element:{endpoint.id}: {label} ({element_type})"
    return f"element:{endpoint.id} ({element_type})"
