from __future__ import annotations

import logging
import hashlib
import json
from collections.abc import Iterable, Mapping
from typing import Any
from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP
from screen_selector.cv.markup_types import require_markup_type_catalog

from screen_selector.selector.domain.models import (
    Edge,
    EdgeEndpoint,
    EdgeType,
    ElementType,
    ScreenElement,
)
from screen_selector.selector.domain.selection_subject import SelectionSubjectKind
from screen_selector.selector.project_io.project_graph import (
    ProjectGraph,
    ProjectGraphEdge,
    ProjectGraphNode,
)

logger = logging.getLogger(__name__)


def build_element_graph(
    elements_data: Mapping[str, Any] | None,
    edges_data: Mapping[str, Any] | Iterable[Any] | None = None,
    *,
    hidden_element_ids: set[str] | None = None,
    hidden_feature_ids: set[str] | None = None,
    tree_module_statuses: Mapping[str, Mapping[str, Any]] | None = None,
    features_data: Mapping[str, Any] | None = None,
    feature_statuses: Mapping[str, Any] | None = None,
    include_ownership_edges: bool = True,
    include_user_relations: bool = True,
) -> ProjectGraph:
    elements = _normalize_elements(elements_data)
    hidden_ids = {str(item) for item in (hidden_element_ids or set()) if str(item or "")}
    module_statuses = {
        str(element_id): dict(entry)
        for element_id, entry in (tree_module_statuses or {}).items()
        if str(element_id or "") and isinstance(entry, Mapping)
    }
    hidden_features = {
        str(item) for item in (hidden_feature_ids or set()) if str(item or "")
    }

    parent_by_id, children_by_parent = _build_parent_maps(elements)
    order, depth_by_id = _ordered_element_ids(elements, children_by_parent, parent_by_id)

    nodes = [
        _node_for_element(
            element_id,
            elements[element_id],
            depth=depth_by_id.get(element_id, 0),
            hidden=element_id in hidden_ids,
            module_entry=module_statuses.get(element_id),
            path=_element_path(element_id, elements, parent_by_id),
        )
        for element_id in order
    ]
    features = dict(features_data or {})
    statuses = dict(feature_statuses or {})
    edges = _hierarchy_edges(parent_by_id, elements)
    for feature_id, feature_obj in features.items():
        resolved_id = str(feature_id or getattr(feature_obj, "id", "") or "")
        if not resolved_id:
            logger.error("Element graph: skip feature without id: %r", feature_obj)
            continue
        owner_id = str(getattr(feature_obj, "owner_element_id", "") or "")
        display_name = str(
            getattr(feature_obj, "display_name", "")
            or getattr(feature_obj, "name", "")
            or resolved_id
        )
        display_id = str(getattr(feature_obj, "display_id", "") or "")
        feature_status = statuses.get(resolved_id)
        issue_status = str(
            getattr(feature_status, "status", "")
            or (
                feature_status.get("status", "")
                if isinstance(feature_status, Mapping)
                else ""
            )
            or "ok"
        )
        issue_count = int(
            getattr(feature_status, "issue_count", 0)
            or (
                feature_status.get("issue_count", 0)
                if isinstance(feature_status, Mapping)
                else 0
            )
        )
        top_issue_code = str(
            getattr(feature_status, "top_issue_code", "")
            or (
                feature_status.get("top_issue_code", "")
                if isinstance(feature_status, Mapping)
                else ""
            )
        )
        owner_path = (
            _element_path(owner_id, elements, parent_by_id)
            if owner_id in elements
            else "Unowned features"
        )
        nodes.append(
            ProjectGraphNode(
                node_id=resolved_id,
                label=display_name,
                kind=_feature_node_kind(feature_obj),
                status=(
                    "hidden"
                    if resolved_id in hidden_features
                    else "error"
                    if issue_status == "error"
                    else "warning"
                    if issue_status == "warning"
                    else "ready"
                ),
                path=f"{owner_path} / {display_name}",
                detail=(
                    f"Feature: {_feature_kind_value(feature_obj)}"
                    + (
                        f"; issues={issue_count}; top={top_issue_code}"
                        if issue_count
                        else ""
                    )
                ),
                tags=tuple(
                    item
                    for item in (
                        f"id={resolved_id}",
                        f"display_id={display_id}" if display_id else "",
                        f"type={_feature_kind_value(feature_obj)}",
                        f"status={issue_status}",
                        f"issue={top_issue_code}" if top_issue_code else "",
                    )
                    if item
                ),
                depth=depth_by_id.get(owner_id, -1) + 1,
                description=_element_value(feature_obj, "description_human"),
                coordinates=_feature_geometry_text(feature_obj),
                entity_type=_feature_entity_text(feature_obj),
                thumbnail_key=_thumbnail_key(feature_obj),
            )
        )
        if owner_id and include_ownership_edges:
            if owner_id in elements:
                edges.append(
                    ProjectGraphEdge(
                        source=owner_id,
                        target=resolved_id,
                        kind="owns_feature",
                    )
                )
            else:
                logger.error(
                    "Element graph: owner %s for feature %s is missing.",
                    owner_id,
                    resolved_id,
                )
    if include_user_relations:
        edges.extend(_relation_edges(edges_data, elements, features))

    return ProjectGraph(nodes=tuple(nodes), edges=tuple(_deduplicate_edges(edges)))


def _normalize_elements(elements_data: Mapping[str, Any] | None) -> dict[str, Any]:
    if not isinstance(elements_data, Mapping):
        if elements_data:
            logger.error(
                "Element graph: invalid elements source type: %s",
                type(elements_data).__name__,
            )
        return {}

    result: dict[str, Any] = {}
    for key, raw in elements_data.items():
        element_id = _element_id(raw, fallback=key)
        if not element_id:
            logger.error("Element graph: skip element without id: key=%r value=%r", key, raw)
            continue
        result[element_id] = raw
    return result


def _build_parent_maps(
    elements: Mapping[str, Any],
) -> tuple[dict[str, str], dict[str, list[str]]]:
    parent_by_id: dict[str, str] = {}
    children_by_parent: dict[str, list[str]] = {element_id: [] for element_id in elements}
    for element_id, element in elements.items():
        parent_id = _element_parent_id(element)
        if not parent_id:
            continue
        if parent_id == element_id:
            logger.error("Element graph: element %s points to itself as parent.", element_id)
            continue
        if parent_id not in elements:
            logger.error(
                "Element graph: parent %s for element %s is missing.",
                parent_id,
                element_id,
            )
            continue
        parent_by_id[element_id] = parent_id
        children_by_parent.setdefault(parent_id, []).append(element_id)
    return parent_by_id, children_by_parent


def _ordered_element_ids(
    elements: Mapping[str, Any],
    children_by_parent: Mapping[str, list[str]],
    parent_by_id: Mapping[str, str],
) -> tuple[list[str], dict[str, int]]:
    visited: set[str] = set()
    visiting: set[str] = set()
    order: list[str] = []
    depth_by_id: dict[str, int] = {}

    def visit(element_id: str, depth: int) -> None:
        if element_id in visited:
            depth_by_id[element_id] = min(depth_by_id.get(element_id, depth), depth)
            return
        if element_id in visiting:
            logger.error("Element graph: cycle detected at element %s.", element_id)
            return
        visiting.add(element_id)
        depth_by_id[element_id] = depth
        order.append(element_id)
        for child_id in sorted(
            children_by_parent.get(element_id, []),
            key=lambda item: _element_sort_key(item, elements.get(item)),
        ):
            visit(child_id, depth + 1)
        visiting.remove(element_id)
        visited.add(element_id)

    roots = [element_id for element_id in elements if element_id not in parent_by_id]
    for element_id in sorted(roots, key=lambda item: _element_sort_key(item, elements[item])):
        visit(element_id, 0)
    for element_id in sorted(elements, key=lambda item: _element_sort_key(item, elements[item])):
        if element_id not in visited:
            logger.error(
                "Element graph: element %s is not reachable from roots; rendering as root.",
                element_id,
            )
            visit(element_id, 0)
    return order, depth_by_id


def _node_for_element(
    element_id: str,
    element: Any,
    *,
    depth: int,
    hidden: bool,
    module_entry: Mapping[str, Any] | None,
    path: str,
) -> ProjectGraphNode:
    element_type = _element_type(element)
    display_type = _element_type_display(element, element_type=element_type)
    status = _element_status(
        hidden=hidden,
        module_entry=module_entry,
    )
    tags = [f"id={element_id}", f"type={display_type}"]
    if hidden:
        tags.append("hidden")
    if module_entry:
        freshness = str(module_entry.get("freshness") or "unknown")
        tags.append(f"module:{freshness}")
    return ProjectGraphNode(
        node_id=element_id,
        label=_element_label(element_id, element),
        kind=_element_kind(element_type, module_entry),
        status=status,
        path=path,
        detail=_element_detail(element, element_type=display_type),
        tags=tuple(tags),
        depth=max(0, int(depth)),
        description=_element_value(element, "description_human"),
        coordinates=_element_geometry_text(element),
        entity_type=_element_entity_text(element, element_type),
        thumbnail_key=_thumbnail_key(element),
    )


def _element_status(
    *,
    hidden: bool,
    module_entry: Mapping[str, Any] | None,
) -> str:
    if hidden:
        return "hidden"
    if not module_entry:
        return "ready"
    freshness = str(module_entry.get("freshness") or "").strip().lower()
    if freshness == "fresh":
        return "ready"
    if freshness in {"stale", "dirty"}:
        return "warning"
    if freshness in {"missing_file", "invalid_json", "schema_invalid", "orphaned"}:
        return "error"
    return "warning"


def _element_kind(element_type: str, module_entry: Mapping[str, Any] | None) -> str:
    if module_entry:
        return "tree_module"
    if element_type == ElementType.SELECTION_AREA.value:
        return "selection_area"
    return "element"


def _hierarchy_edges(
    parent_by_id: Mapping[str, str],
    elements: Mapping[str, Any],
) -> list[ProjectGraphEdge]:
    return [
        ProjectGraphEdge(source=parent_id, target=element_id, kind=EdgeType.HIERARCHY.value)
        for element_id, parent_id in sorted(
            parent_by_id.items(),
            key=lambda item: (
                _element_sort_key(item[1], elements.get(item[1])),
                _element_sort_key(item[0], elements.get(item[0])),
            ),
        )
    ]


def _relation_edges(
    edges_data: Mapping[str, Any] | Iterable[Any] | None,
    elements: Mapping[str, Any],
    features: Mapping[str, Any],
) -> list[ProjectGraphEdge]:
    result: list[ProjectGraphEdge] = []
    for raw in _iter_edges(edges_data):
        source, target, kind, edge_id = _edge_parts(raw)
        if source is None or target is None:
            logger.error("Element graph: skip edge without endpoints: %r", raw)
            continue
        if source == target:
            logger.error("Element graph: skip self edge for subject %s.", source)
            continue
        if not _endpoint_exists(source, elements, features) or not _endpoint_exists(
            target,
            elements,
            features,
        ):
            logger.error(
                "edge_graph_render_missing_endpoint: %s -> %s.",
                source,
                target,
            )
            continue
        if not edge_id:
            logger.error("Element graph: skip relation without id: %r", raw)
            continue
        result.append(
            ProjectGraphEdge(
                source=source.id,
                target=target.id,
                kind=kind,
                edge_id=edge_id,
            )
        )
    return result


def _iter_edges(edges_data: Mapping[str, Any] | Iterable[Any] | None) -> Iterable[Any]:
    if edges_data is None:
        return ()
    if isinstance(edges_data, Mapping):
        return tuple(edges_data.values())
    return tuple(edges_data)


def _edge_parts(
    raw: Any,
) -> tuple[EdgeEndpoint | None, EdgeEndpoint | None, str, str]:
    if isinstance(raw, Edge):
        return raw.source, raw.target, _edge_kind(raw.edge_type), str(raw.id or "")
    if isinstance(raw, Mapping):
        source = _endpoint_from_mapping(raw.get("source"))
        target = _endpoint_from_mapping(raw.get("target"))
        kind = raw.get("edge_type") or raw.get("type") or raw.get("kind")
        return source, target, _edge_kind(kind), str(raw.get("id") or "")
    return (
        None,
        None,
        _edge_kind(getattr(raw, "edge_type", "")),
        str(getattr(raw, "id", "") or ""),
    )


def _endpoint_from_mapping(raw: Any) -> EdgeEndpoint | None:
    if not isinstance(raw, Mapping):
        return None
    try:
        return EdgeEndpoint(kind=raw.get("kind", ""), id=raw.get("id", ""))
    except (TypeError, ValueError):
        return None


def _endpoint_exists(
    endpoint: EdgeEndpoint,
    elements: Mapping[str, Any],
    features: Mapping[str, Any],
) -> bool:
    if endpoint.kind == SelectionSubjectKind.ELEMENT:
        return endpoint.id in elements
    return endpoint.id in features


def _feature_kind_value(feature: Any) -> str:
    kind = getattr(feature, "kind", "feature")
    return str(kind.value if hasattr(kind, "value") else kind or "feature")


def _feature_node_kind(feature: Any) -> str:
    return f"feature_{_feature_kind_value(feature)}"


def _edge_kind(value: Any) -> str:
    raw = value.value if hasattr(value, "value") else str(value or "")
    raw = raw.strip().lower() or EdgeType.ASSOCIATION.value
    return raw.replace(" ", "_").replace("-", "_")


def _deduplicate_edges(edges: Iterable[ProjectGraphEdge]) -> list[ProjectGraphEdge]:
    result: list[ProjectGraphEdge] = []
    seen: set[tuple[str, str, str]] = set()
    for edge in edges:
        key = (edge.source, edge.target, edge.kind)
        if key in seen:
            continue
        seen.add(key)
        result.append(edge)
    return result


def _element_id(element: Any, *, fallback: Any = "") -> str:
    if isinstance(element, ScreenElement):
        return str(element.id or fallback or "")
    if isinstance(element, Mapping):
        return str(element.get("id") or fallback or "")
    return str(getattr(element, "id", "") or fallback or "")


def _element_parent_id(element: Any) -> str:
    if isinstance(element, ScreenElement):
        return str(element.parent_id or "")
    if isinstance(element, Mapping):
        return str(element.get("parent_id") or "")
    return str(getattr(element, "parent_id", "") or "")


def _element_label(element_id: str, element: Any) -> str:
    if isinstance(element, ScreenElement):
        return str(element.name or f"Element {element_id}")
    if isinstance(element, Mapping):
        return str(element.get("name") or element.get("label") or f"Element {element_id}")
    return str(
        getattr(element, "name", "")
        or getattr(element, "label", "")
        or f"Element {element_id}"
    )


def _element_type(element: Any) -> str:
    if isinstance(element, ScreenElement):
        raw = element.element_type
    elif isinstance(element, Mapping):
        raw = element.get("element_type") or ElementType.GENERIC.value
    else:
        raw = getattr(element, "element_type", ElementType.GENERIC.value)
    raw = raw.value if hasattr(raw, "value") else str(raw or "")
    return raw.strip().lower() or ElementType.GENERIC.value


def _element_type_display(element: Any, *, element_type: str) -> str:
    type_catalog_id = _element_value(element, "type_catalog_id")
    type_id = _element_value(element, "type_id")
    if type_catalog_id and type_id:
        return f"{type_catalog_id}:{type_id}"
    return element_type


def _element_detail(element: Any, *, element_type: str) -> str:
    geometry = _element_geometry_text(element)
    description = _first_non_empty_text(
        _element_value(element, "description_human"),
        _element_value(element, "ocr_text"),
    )
    parts = [element_type]
    if geometry:
        parts.append(geometry)
    if description:
        parts.append(description[:96])
    return " · ".join(parts)


def _entity_type_text(kind: str) -> str:
    # Domain kind, independent of hierarchy/rendering kind or owner geometry.
    labels = {
        "generic": QT_TRANSLATE_NOOP("ElementGraphWidget", "Область"),
        "selection_area": QT_TRANSLATE_NOOP("ElementGraphWidget", "Область выбора"),
        "pixel": QT_TRANSLATE_NOOP("ElementGraphWidget", "Пиксель"),
        "region": QT_TRANSLATE_NOOP("ElementGraphWidget", "Область"),
        "pattern": QT_TRANSLATE_NOOP("ElementGraphWidget", "Шаблон"),
        "region_grid": QT_TRANSLATE_NOOP("ElementGraphWidget", "Сетка областей"),
        "static_diff": QT_TRANSLATE_NOOP("ElementGraphWidget", "Разница изображений"),
        "image": QT_TRANSLATE_NOOP("ElementGraphWidget", "Изображение"),
        "container": QT_TRANSLATE_NOOP("ElementGraphWidget", "Контейнер"),
    }
    return QCoreApplication.translate("ElementGraphWidget", labels[kind]) if kind in labels else kind


def _shape_text(kind: str) -> str:
    # Same authored shapes and names as the Canvas authoring status bar.
    names = {
        "rect": QT_TRANSLATE_NOOP("CanvasAuthoring", "Прямоугольник"),
        "ellipse": QT_TRANSLATE_NOOP("CanvasAuthoring", "Эллипс"),
        "polygon": QT_TRANSLATE_NOOP("CanvasAuthoring", "Многоугольник"),
        "path": QT_TRANSLATE_NOOP("CanvasAuthoring", "Контур"),
        "polyline": QT_TRANSLATE_NOOP("CanvasAuthoring", "Контур"),
        "point": QT_TRANSLATE_NOOP("CanvasAuthoring", "Точка"),
    }
    if not kind:
        return ""
    if kind in names:
        return QCoreApplication.translate("CanvasAuthoring", names[kind])
    return QCoreApplication.translate("ElementGraphWidget", "Неизвестная форма")


def _element_entity_text(element: Any, element_type: str) -> str:
    catalog_id = _element_value(element, "type_catalog_id")
    type_id = _element_value(element, "type_id")
    if catalog_id or type_id:
        try:
            definition = require_markup_type_catalog(catalog_id).require_type(type_id)
        except ValueError:
            role = QCoreApplication.translate("ElementGraphWidget", "Неизвестный тип")
        else:
            role = _catalog_role_text(definition.label)
    else:
        role = _entity_type_text(element_type)
    if isinstance(element, Mapping):
        geometry = element.get("geometry")
        shape = str(geometry.get("type") or "") if isinstance(geometry, Mapping) else ""
        shape = shape or str(element.get("geometry_type") or "")
    else:
        shape = str(getattr(element, "geometry_type", "") or "")
    return " · ".join(part for part in (role, _shape_text(shape)) if part)


def _catalog_role_text(label: str) -> str:
    # Translate the catalog's actual label, never derive a role from an ID or
    # substitute another class for an unavailable catalog/type.
    names = {
        "Object": QT_TRANSLATE_NOOP("ElementGraphWidget", "Объект"),
        "Object Part": QT_TRANSLATE_NOOP("ElementGraphWidget", "Часть объекта"),
        "Region": QT_TRANSLATE_NOOP("ElementGraphWidget", "Область"),
        "Image": QT_TRANSLATE_NOOP("ElementGraphWidget", "Изображение"),
        "Container": QT_TRANSLATE_NOOP("ElementGraphWidget", "Контейнер"),
        "Selection Area": QT_TRANSLATE_NOOP("ElementGraphWidget", "Область выбора"),
        "Pattern": QT_TRANSLATE_NOOP("ElementGraphWidget", "Шаблон"),
        "Text": QT_TRANSLATE_NOOP("ElementGraphWidget", "Текст"),
        "Symbol": QT_TRANSLATE_NOOP("ElementGraphWidget", "Символ"),
        "Background": QT_TRANSLATE_NOOP("ElementGraphWidget", "Фон"),
        "Mask": QT_TRANSLATE_NOOP("ElementGraphWidget", "Маска"),
    }
    return (QCoreApplication.translate("ElementGraphWidget", names[label]) if label in names
            else QCoreApplication.translate("MarkupTypeCatalog", label))


def _feature_entity_text(feature: Any) -> str:
    kind = _feature_kind_value(feature)
    role = _entity_type_text(kind)
    if kind == "pixel":
        return role
    shape = str(getattr(getattr(feature, "geometry", None), "type", "") or "")
    return " · ".join(part for part in (role, _shape_text(shape)) if part)


def _feature_geometry_text(feature: Any) -> str:
    point = getattr(feature, "point", None)
    if _feature_kind_value(feature) == "pixel" and point is not None:
        return f"x={point.x}, y={point.y}"
    geometry = getattr(feature, "geometry", None)
    if geometry is not None:
        return f"{geometry.w}x{geometry.h} @ {geometry.x},{geometry.y}"
    return ""


def _thumbnail_key(item: Any) -> str:
    """Cheap authored-input identity; never read pixels while projecting a graph."""
    def value(key, default=None):
        return item.get(key, default) if isinstance(item, Mapping) else getattr(item, key, default)

    properties = value("properties", {}) or {}
    geometry = value("geometry")
    if geometry is not None and not isinstance(geometry, Mapping):
        geometry = {key: getattr(geometry, key) for key in (
            "type", "bbox", "points", "coordinate_space", "source_size",
            "source_revision", "geometry_revision", "closed")}
    point = value("point")
    if point is not None and not isinstance(point, Mapping):
        point = dict(x=point.x, y=point.y, space=getattr(point.space, "value", point.space))
    payload = dict(
        geometry=geometry, point=point, source=value("source", {}),
        geometry_type=value("geometry_type"), geometry_data=value("geometry_data"),
        bounding_box=value("bounding_box"),
        bounds=[value(key) for key in ("x1", "y1", "x2", "y2", "width", "height")],
        properties={key: val for key, val in properties.items() if key.startswith("geometry_")},
    )
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":")).encode("utf-8")).hexdigest()


def _element_geometry_text(element: Any) -> str:
    if isinstance(element, ScreenElement):
        return f"{element.width}x{element.height} @ {element.x1},{element.y1}"
    if isinstance(element, Mapping):
        raw_bbox = element.get("bounding_box")
        bbox = raw_bbox if isinstance(raw_bbox, Mapping) else {}
        x1 = _int_value(bbox.get("x1", element.get("x1", 0)))
        y1 = _int_value(bbox.get("y1", element.get("y1", 0)))
        width = _int_value(bbox.get("width", element.get("width", 0)))
        height = _int_value(bbox.get("height", element.get("height", 0)))
        if width or height:
            return f"{width}x{height} @ {x1},{y1}"
    return ""


def _element_path(
    element_id: str,
    elements: Mapping[str, Any],
    parent_by_id: Mapping[str, str],
) -> str:
    path: list[str] = []
    seen: set[str] = set()
    current = element_id
    while current and current in elements and current not in seen:
        seen.add(current)
        path.append(_element_label(current, elements[current]))
        current = parent_by_id.get(current, "")
    path.reverse()
    return " / ".join(path)


def _element_sort_key(element_id: str, element: Any) -> tuple[int, int, str, str]:
    numeric = int(element_id) if str(element_id).isdigit() else 0
    has_numeric = 0 if str(element_id).isdigit() else 1
    return (
        has_numeric,
        numeric,
        _element_label(element_id, element).casefold(),
        str(element_id),
    )


def _element_value(element: Any, key: str) -> str:
    if isinstance(element, Mapping):
        return str(element.get(key) or "")
    return str(getattr(element, key, "") or "")


def _first_non_empty_text(*values: str) -> str:
    for value in values:
        text = " ".join(str(value or "").split())
        if text:
            return text
    return ""


def _int_value(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0
