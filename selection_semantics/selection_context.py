"""Selector context snapshots for semantic command decisions."""

from __future__ import annotations

import logging
import hashlib
import json
from typing import Any, Mapping
from weakref import ref

from screen_selector.selector.application.annotation_requirement_policy import (
    TARGET_KIND_EDGE,
    TARGET_KIND_ELEMENT,
    TARGET_KIND_FEATURE,
    TARGET_KIND_FEATURE_MATCH,
)
from screen_selector.selector.application.feature_operation_history import (
    compact_feature_operation_history,
)
from screen_selector.selector.domain.features import FeatureMatch, ImagePrimitiveFeature
from screen_selector.selector.domain.models import Edge, ScreenElement
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.persistence.serializers import (
    edge_to_dict,
    feature_match_to_dict,
    image_primitive_feature_to_dict,
    screen_element_to_dict,
)
from screen_selector.cv.markup_types import (
    MarkupTypeCatalog,
    active_markup_type_catalog_for_owner,
    require_markup_type_catalog,
)

from .project_visual_context_adapter import (
    build_project_element_visual_context,
    enrich_project_payload_with_manifest_visual_context,
)

logger = logging.getLogger(__name__)

DEFAULT_RECENT_ELEMENT_LIMIT = 5


class ProjectPayloadSelectionContextAdapter:
    """Adapt canonical project payload sections into LLM/rule context."""

    def __init__(
        self,
        project_payload: Mapping[str, Any] | None,
        *,
        source: str = "project_payload",
        active_markup_catalog: MarkupTypeCatalog | Mapping[str, Any] | str | None = None,
    ) -> None:
        self.project_payload = dict(project_payload or {})
        self.source = str(source or "project_payload")
        self.active_markup_catalog = _coerce_markup_catalog(active_markup_catalog)

    def selector_context(
        self,
        *,
        selection_subject_kind: str = "",
        selection_subject_id: str = "",
        include_full_map: bool = True,
        recent_element_limit: int = DEFAULT_RECENT_ELEMENT_LIMIT,
    ) -> dict[str, Any]:
        elements = [
            _element_context_from_project(
                item,
                index,
                active_catalog_id=self.active_markup_catalog["catalog_id"],
            )
            for index, item in enumerate(_dict_items(self.project_payload.get("gui_elements")))
        ]
        ordered_elements = _ordered_elements(elements)
        element_order = [item["id"] for item in ordered_elements]
        features = [
            _feature_context_from_project(item)
            for item in _dict_items(self.project_payload.get("image_features"))
        ]
        subject_kind = str(selection_subject_kind or "")
        subject_id = str(selection_subject_id or "")
        current_feature_id = subject_id if subject_kind == TARGET_KIND_FEATURE else ""
        selected_feature = next(
            (item for item in features if item["id"] == current_feature_id),
            None,
        )
        current_element_id = (
            subject_id
            if subject_kind == TARGET_KIND_ELEMENT
            else str((selected_feature or {}).get("owner_element_id") or "")
        )
        previous_element_id = previous_id_in_order(element_order, current_element_id)
        feature_matches = [
            _feature_match_context_from_project(item)
            for item in _dict_items(self.project_payload.get("feature_matches"))
        ]
        edges = [
            _edge_context_from_project(item)
            for item in _dict_items(self.project_payload.get("edges"))
        ]
        feature_operation_history = compact_feature_operation_history(
            self.project_payload.get("feature_operation_history")
        )
        context = {
            "source": self.source,
            "project_payload_sections": {
                "gui_elements": len(elements),
                "image_features": len(features),
                "feature_matches": len(feature_matches),
                "edges": len(edges),
                "feature_operation_history": len(feature_operation_history),
            },
            "markup_type_catalog": dict(self.active_markup_catalog),
            "element_order": list(element_order),
            "current_element_id": current_element_id,
            "current_feature_id": current_feature_id,
            "selection_subject_kind": subject_kind,
            "selection_subject_id": subject_id,
            "previous_element_id": previous_element_id,
            "last_created_element_id": element_order[-1] if element_order else "",
            "previous_created_element_id": (
                element_order[-2] if len(element_order) >= 2 else ""
            ),
            "elements": ordered_elements,
            "features": features,
            "feature_matches": feature_matches,
            "edges": edges,
            "feature_operation_history": feature_operation_history,
            "visual_context_diagnostics": _diagnostic_items(
                self.project_payload.get("visual_context_diagnostics")
            ),
        }
        return _context_with_scope(
            context,
            include_full_map=include_full_map,
            recent_element_limit=recent_element_limit,
        )


class SelectionContextProvider:
    """Build semantic command context from selector runtime state."""

    def __init__(self, *, main_window: object) -> None:
        self.main_window = main_window

    def capture_review_state(self, bound):
        """Observe live canonical owners, never the compact/cached LLM projection."""
        from .intents import SemanticAction
        from .review_state import SemanticReviewState

        canvas = getattr(self.main_window, "canvas_controller", None)
        history = getattr(self.main_window, "project_undo_service", None)
        if canvas is None or history is None:
            raise ValueError("Semantic review requires the live project and history owners")
        generation = history.project_generation
        source_revision = canvas.source_revision
        source_token = canvas.geometry_source_revision_token()
        if type(generation) is not int or generation < 0:
            raise ValueError("Semantic review project generation is invalid")
        if type(source_revision) is not int or source_revision < 0 or not source_token:
            raise ValueError("Semantic review source identity is unavailable")

        targets = []
        if bound.intent.target_kind in {"element", "feature", "edge"}:
            targets.append((bound.intent.target_kind, bound.intent.target_id))
        if bound.parent_element_id:
            targets.append(("element", bound.parent_element_id))
        if bound.selection_area_subjects is not None:
            targets.extend(("element", identity) for identity in bound.selection_area_subjects[0])
            targets.extend(("feature", identity) for identity in bound.selection_area_subjects[1])
        target_refs = tuple(dict.fromkeys(targets))
        owners = [ref(canvas), ref(history)]
        state = {
            "project_generation": generation,
            "history_entry_id": history.current_entry_id(),
            "source_revision": source_revision,
            "source_token": source_token,
            "mode": self.current_mode(),
            "markup_type_catalog": active_markup_type_catalog_for_owner(self.main_window).to_dict(),
            "targets": [],
        }
        target_maps = {
            "element": ("elements_map", ScreenElement, screen_element_to_dict),
            "feature": ("features_map", ImagePrimitiveFeature, image_primitive_feature_to_dict),
            "edge": ("edges_map", Edge, edge_to_dict),
        }
        for kind, identity in target_refs:
            attr, expected_type, serialize = target_maps[kind]
            item = getattr(canvas, attr).get(identity)
            if not isinstance(item, expected_type):
                raise ValueError(f"Semantic review target is missing: {kind}:{identity}")
            owners.append(ref(item))
            state["targets"].append({"kind": kind, "id": identity, "state": serialize(item)})
        if bound.intent.action == SemanticAction.CREATE_HIERARCHY_TO_PREVIOUS.value:
            state["previous_element_id"] = self.previous_element_id(bound.intent.target_id)
        if bound.intent.action == SemanticAction.REQUEST_SELECTION_AREA_FROM_SUBJECTS.value:
            state["selection_area_subjects"] = (
                self.main_window.info_panel_controller.semantic_selection_area_subjects()
            )
        if bound.intent.action == SemanticAction.REQUEST_TOOL_MODE.value:
            state["mode_catalog"] = self.mode_catalog()
        digest = hashlib.sha256(json.dumps(
            state, ensure_ascii=False, sort_keys=True, allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")).hexdigest()
        return SemanticReviewState(
            digest, generation, source_revision, str(source_token), target_refs, tuple(owners),
        )

    def selector_context(
        self,
        *,
        include_full_map: bool | None = None,
        recent_element_limit: int | None = None,
    ) -> dict[str, Any]:
        subject = self.selection_subject()
        context_settings = self._context_settings()
        if include_full_map is None:
            include_full_map = context_settings["include_full_map"]
        if recent_element_limit is None:
            recent_element_limit = context_settings["recent_element_limit"]
        payload, source = self._project_payload()
        return ProjectPayloadSelectionContextAdapter(
            payload,
            source=source,
            active_markup_catalog=self._active_markup_type_catalog(),
        ).selector_context(
            selection_subject_kind=subject_kind_value(subject),
            selection_subject_id=str(getattr(subject, "id", "") or ""),
            include_full_map=bool(include_full_map),
            recent_element_limit=int(recent_element_limit),
        )

    def selection_vision_context(
        self,
        selector_context: Mapping[str, Any] | None = None,
    ) -> object:
        from selection_semantics.vision_context import (
            build_selection_vision_context_from_selector_context,
        )

        subject = self.selection_subject()
        subject_kind = subject_kind_value(subject)
        subject_id = str(getattr(subject, "id", "") or "")
        return build_selection_vision_context_from_selector_context(
            selector_context or self.selector_context(),
            target_kind=subject_kind,
            target_id=subject_id,
        )

    def previous_element_id(self, child_id: str) -> str:
        canvas = getattr(self.main_window, "canvas_controller", None)
        # The previous object is an apply dependency, so use the current owner.
        elements = [
            _element_context_from_project(item, index)
            for index, item in enumerate(_live_gui_elements(canvas))
        ]
        element_order = [item["id"] for item in _ordered_elements(elements)]
        return previous_id_in_order(element_order, str(child_id or ""))

    def resolve_target(self, target_id: str) -> tuple[str, str]:
        raw = str(target_id or "").strip()
        if not raw:
            subject = self.selection_subject()
            return subject_kind_value(subject), str(getattr(subject, "id", "") or "")
        context = self.selector_context(include_full_map=True)
        if raw in {str(item.get("id") or "") for item in context.get("feature_matches", [])}:
            return TARGET_KIND_FEATURE_MATCH, raw
        if raw in {str(item.get("id") or "") for item in context.get("features", [])}:
            return TARGET_KIND_FEATURE, raw
        if raw in {str(item.get("id") or "") for item in context.get("edges", [])}:
            return TARGET_KIND_EDGE, raw
        return TARGET_KIND_ELEMENT, raw

    def selection_subject(self) -> SelectionSubject:
        canvas = getattr(self.main_window, "canvas_controller", None)
        subject = getattr(canvas, "selection_subject", None)
        if isinstance(subject, SelectionSubject):
            return subject
        info_panel = getattr(self.main_window, "info_panel_controller", None)
        subject = getattr(info_panel, "current_selection_subject", None)
        if isinstance(subject, SelectionSubject):
            return subject
        return SelectionSubject.none()

    def current_mode(self) -> str:
        canvas = getattr(self.main_window, "canvas_controller", None)
        mode = getattr(canvas, "mode", "")
        return str(getattr(mode, "value", mode) or "")

    def _active_markup_type_catalog(self) -> dict[str, Any]:
        try:
            return active_markup_type_catalog_for_owner(self.main_window).to_dict()
        except Exception:
            logger.exception("selection_semantics.active_markup_catalog_failed")
            return _coerce_markup_catalog(None)

    def mode_catalog(self) -> list[dict[str, Any]]:
        tools_panel = getattr(self.main_window, "tools_panel", None)
        catalog_getter = getattr(tools_panel, "mode_catalog", None)
        if not callable(catalog_getter):
            return []
        result = []
        for item in catalog_getter():
            result.append(
                {
                    "mode": str(getattr(item, "mode", "") or ""),
                    "purpose": str(getattr(item, "purpose", "") or ""),
                    "shape": str(getattr(item, "shape", "") or ""),
                    "feature_kind": str(getattr(item, "feature_kind", "") or ""),
                    "panel_group": str(getattr(item, "panel_group", "") or ""),
                }
            )
        return result

    def _project_payload(self) -> tuple[dict[str, Any], str]:
        canvas = getattr(self.main_window, "canvas_controller", None)
        data_manager = getattr(canvas, "data_manager", None) if canvas is not None else None
        cached_payload = _project_payload_from_runtime_cache(data_manager)
        if cached_payload:
            return (
                enrich_project_payload_with_manifest_visual_context(
                    cached_payload,
                    data_manager,
                ),
                "data_manager_project_payload",
            )
        payload = build_live_project_payload(canvas)
        return (
            enrich_project_payload_with_manifest_visual_context(payload, data_manager),
            "live_project_payload",
        )

    def _context_settings(self) -> dict[str, Any]:
        settings_manager = getattr(self.main_window, "settings_manager", None)
        if settings_manager is None:
            canvas = getattr(self.main_window, "canvas_controller", None)
            settings_manager = getattr(canvas, "settings_manager", None)
        include_full_map = _settings_value(
            settings_manager,
            "selection_semantics.context.include_full_map",
            False,
            bool,
        )
        recent_element_limit = _settings_value(
            settings_manager,
            "selection_semantics.context.recent_element_limit",
            DEFAULT_RECENT_ELEMENT_LIMIT,
            int,
        )
        return {
            "include_full_map": bool(include_full_map),
            "recent_element_limit": _bounded_int(
                recent_element_limit,
                1,
                50,
                DEFAULT_RECENT_ELEMENT_LIMIT,
            ),
        }


def build_live_project_payload(canvas_controller: object) -> dict[str, Any]:
    """Build a lightweight project-shaped payload without writing artifacts."""

    if canvas_controller is None:
        return {
            "gui_elements": [],
            "image_features": [],
            "feature_matches": [],
            "edges": [],
            "feature_operation_history": [],
        }
    return {
        "gui_elements": _live_gui_elements(canvas_controller),
        "image_features": _live_image_features(canvas_controller),
        "feature_matches": _live_feature_matches(canvas_controller),
        "edges": _live_edges(canvas_controller),
        "feature_operation_history": compact_feature_operation_history(
            getattr(canvas_controller, "feature_operation_history", None)
        ),
    }


def subject_kind_value(subject: SelectionSubject) -> str:
    value = getattr(subject, "kind", "")
    return str(getattr(value, "value", value) or "")


def previous_id_in_order(element_order: list[str], current_element_id: str) -> str:
    current = str(current_element_id or "").strip()
    if current and current in element_order:
        index = element_order.index(current)
        return element_order[index - 1] if index > 0 else ""
    if len(element_order) >= 2:
        return element_order[-2]
    return ""


def _coerce_markup_catalog(
    catalog: MarkupTypeCatalog | Mapping[str, Any] | str | None,
) -> dict[str, Any]:
    if isinstance(catalog, MarkupTypeCatalog):
        return catalog.to_dict()
    if isinstance(catalog, Mapping):
        catalog_id = str(catalog.get("catalog_id") or "").strip()
        if catalog_id:
            return {
                "catalog_id": catalog_id,
                "type_namespace": str(catalog.get("type_namespace") or ""),
                "label": str(catalog.get("label") or catalog_id),
                "cv_mode": str(catalog.get("cv_mode") or ""),
                "types": [
                    dict(item)
                    for item in list(catalog.get("types") or [])
                    if isinstance(item, Mapping)
                ],
            }
    if isinstance(catalog, str) and catalog.strip():
        return require_markup_type_catalog(catalog).to_dict()
    return require_markup_type_catalog("gui_automation").to_dict()


def _context_with_scope(
    context: dict[str, Any],
    *,
    include_full_map: bool,
    recent_element_limit: int,
) -> dict[str, Any]:
    limit = _bounded_int(recent_element_limit, 1, 50, DEFAULT_RECENT_ELEMENT_LIMIT)
    elements = [dict(item) for item in context.get("elements", []) if isinstance(item, Mapping)]
    features = [dict(item) for item in context.get("features", []) if isinstance(item, Mapping)]
    feature_matches = [
        dict(item)
        for item in context.get("feature_matches", [])
        if isinstance(item, Mapping)
    ]
    edges = [dict(item) for item in context.get("edges", []) if isinstance(item, Mapping)]
    if include_full_map:
        scoped = dict(context)
        scoped["elements"] = elements
        scoped["features"] = features
        scoped["feature_matches"] = feature_matches
        scoped["edges"] = edges
        scoped["context_scope"] = {
            "include_full_map": True,
            "recent_element_limit": limit,
            "included_element_ids": [str(item.get("id") or "") for item in elements],
            "full_counts": _context_counts(elements, features, feature_matches, edges),
            "truncated": False,
        }
        return scoped

    included_element_ids = _compact_element_ids(context, elements, limit)
    included = set(included_element_ids)
    compact_elements = [
        item for item in elements if str(item.get("id") or "") in included
    ]
    compact_features = [
        item
        for item in features
        if str(item.get("owner_element_id") or "") in included
        or str(item.get("id") or "") == str(context.get("current_feature_id") or "")
    ]
    included_feature_ids = {
        str(item.get("id") or "") for item in compact_features if str(item.get("id") or "")
    }
    compact_feature_matches = [
        item
        for item in feature_matches
        if str(item.get("feature_id") or "") in included_feature_ids
    ]
    compact_edges = [
        item
        for item in edges
        if (
            _edge_endpoint_in(item.get("source"), included, included_feature_ids)
            or _edge_endpoint_in(item.get("target"), included, included_feature_ids)
        )
    ]
    scoped = dict(context)
    scoped["elements"] = compact_elements
    scoped["features"] = compact_features
    scoped["feature_matches"] = compact_feature_matches
    scoped["edges"] = compact_edges
    scoped["recent_element_ids"] = list(included_element_ids)
    scoped["context_scope"] = {
        "include_full_map": False,
        "recent_element_limit": limit,
        "included_element_ids": list(included_element_ids),
        "full_counts": _context_counts(elements, features, feature_matches, edges),
        "truncated": (
            len(compact_elements) < len(elements)
            or len(compact_features) < len(features)
            or len(compact_feature_matches) < len(feature_matches)
            or len(compact_edges) < len(edges)
        ),
    }
    return scoped


def _compact_element_ids(
    context: Mapping[str, Any],
    elements: list[dict[str, Any]],
    recent_element_limit: int,
) -> list[str]:
    order = [str(item or "") for item in context.get("element_order", []) if str(item or "")]
    if not order:
        order = [str(item.get("id") or "") for item in elements if str(item.get("id") or "")]
    current = str(context.get("current_element_id") or "")
    previous = str(context.get("previous_element_id") or "")
    last_created = str(context.get("last_created_element_id") or "")
    previous_created = str(context.get("previous_created_element_id") or "")
    recent = order[-recent_element_limit:] if recent_element_limit > 0 else []
    priority = _ordered_unique([previous_created, last_created, previous, current, *recent])
    priority_set = set(priority)
    return [item for item in order if item in priority_set]


def _context_counts(
    elements: list[dict[str, Any]],
    features: list[dict[str, Any]],
    feature_matches: list[dict[str, Any]],
    edges: list[dict[str, Any]],
) -> dict[str, int]:
    return {
        "elements": len(elements),
        "features": len(features),
        "feature_matches": len(feature_matches),
        "edges": len(edges),
    }


def _ordered_unique(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        raw = str(value or "").strip()
        if not raw or raw in seen:
            continue
        seen.add(raw)
        result.append(raw)
    return result


def _settings_value(
    settings_manager: object,
    key: str,
    default: Any,
    expected_type: type,
) -> Any:
    if settings_manager is None:
        return default
    getter = getattr(settings_manager, "get_setting", None)
    if not callable(getter):
        logger.error("selection_semantics.settings_manager_missing_get_setting")
        return default
    try:
        return getter(key, default, expected_type=expected_type)
    except TypeError:
        try:
            return getter(key, default)
        except Exception:
            logger.exception("selection_semantics.context_setting_read_failed")
            return default
    except Exception:
        logger.exception("selection_semantics.context_setting_read_failed")
        return default


def _bounded_int(value: object, minimum: int, maximum: int, default: int) -> int:
    try:
        numeric = int(value)
    except Exception:
        logger.error(
            "selection_semantics.context_setting_invalid: %r is not int; using %r",
            value,
            default,
        )
        return default
    if minimum <= numeric <= maximum:
        return numeric
    logger.error(
        "selection_semantics.context_setting_invalid: %r is outside [%s, %s]; using %r",
        value,
        minimum,
        maximum,
        default,
    )
    return default


def _project_payload_from_runtime_cache(data_manager: object) -> dict[str, Any]:
    if data_manager is None:
        return {}
    for name in (
        "get_current_project_payload",
        "get_current_project_payload_snapshot",
        "get_current_semantic_project_payload",
    ):
        getter = getattr(data_manager, name, None)
        if not callable(getter):
            continue
        try:
            payload = getter()
        except Exception:
            logger.exception("selection_semantics.project_payload_cache_failed")
            continue
        if _has_project_sections(payload):
            return dict(payload)
    for name in (
        "current_project_payload",
        "current_project_payload_snapshot",
        "current_semantic_project_payload",
    ):
        payload = getattr(data_manager, name, None)
        if _has_project_sections(payload):
            return dict(payload)
    return {}


def _has_project_sections(payload: object) -> bool:
    return isinstance(payload, Mapping) and any(
        key in payload for key in ("gui_elements", "image_features", "edges")
    )


def _live_gui_elements(canvas_controller: object) -> list[dict[str, Any]]:
    elements_map = getattr(canvas_controller, "elements_map", None)
    if not isinstance(elements_map, dict):
        selection_manager = getattr(canvas_controller, "graph_manager", None)
        elements_map = getattr(selection_manager, "elements", {})
    result: list[dict[str, Any]] = []
    for element in (elements_map or {}).values():
        if isinstance(element, ScreenElement):
            result.append(screen_element_to_dict(element))
        elif isinstance(element, Mapping):
            result.append(dict(element))
    return result


def _live_image_features(canvas_controller: object) -> list[dict[str, Any]]:
    features_map = getattr(canvas_controller, "features_map", None)
    result: list[dict[str, Any]] = []
    feature_values = (features_map or {}).values() if isinstance(features_map, dict) else []
    for feature in feature_values:
        if isinstance(feature, ImagePrimitiveFeature):
            result.append(image_primitive_feature_to_dict(feature))
        elif isinstance(feature, Mapping):
            result.append(dict(feature))
    return result


def _live_feature_matches(canvas_controller: object) -> list[dict[str, Any]]:
    matches_map = getattr(canvas_controller, "feature_matches_map", None)
    result: list[dict[str, Any]] = []
    match_values = (matches_map or {}).values() if isinstance(matches_map, dict) else []
    for match in match_values:
        if isinstance(match, FeatureMatch):
            result.append(feature_match_to_dict(match))
        elif isinstance(match, Mapping):
            result.append(dict(match))
    return result


def _live_edges(canvas_controller: object) -> list[dict[str, Any]]:
    edges_map = getattr(canvas_controller, "edges_map", None)
    if not isinstance(edges_map, dict):
        graph_manager = getattr(canvas_controller, "graph_manager", None)
        if graph_manager is not None and hasattr(graph_manager, "get_all_edges"):
            try:
                edges_map = graph_manager.get_all_edges()
            except Exception:
                logger.exception("selection_semantics.project_edges_read_failed")
                edges_map = {}
        elif graph_manager is not None:
            edges_map = getattr(graph_manager, "edge_objects", {})
    result: list[dict[str, Any]] = []
    edge_values = (edges_map or {}).values() if isinstance(edges_map, dict) else []
    for edge in edge_values:
        if isinstance(edge, Edge):
            result.append(edge_to_dict(edge))
        elif isinstance(edge, Mapping):
            result.append(dict(edge))
    return result


def _dict_items(value: object) -> list[dict[str, Any]]:
    if isinstance(value, Mapping):
        raw_items = value.values()
    elif isinstance(value, (list, tuple)):
        raw_items = value
    else:
        raw_items = []
    return [dict(item) for item in raw_items if isinstance(item, Mapping)]


def _diagnostic_items(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, (list, tuple)):
        return []
    return [dict(item) for item in value if isinstance(item, Mapping)]


def _ordered_elements(elements: list[dict[str, Any]]) -> list[dict[str, Any]]:
    indexed = list(enumerate(elements))
    return [
        item
        for _index, item in sorted(
            indexed,
            key=lambda pair: _element_order_key(pair[1], pair[0]),
        )
    ]


def _element_order_key(element: Mapping[str, Any], index: int) -> tuple[int, Any, int]:
    # This is the normalized context, not the persisted properties dictionary.
    sequence = element.get("created_sequence")
    if _is_int_like(sequence):
        return (0, int(sequence), index)
    element_id = str(element.get("id") or "")
    if element_id.isdigit():
        return (2, int(element_id), index)
    return (3, index, index)


def _is_int_like(value: object) -> bool:
    try:
        int(str(value))
    except Exception:
        return False
    return str(value).strip() != ""


def _element_context_from_project(
    element: Mapping[str, Any],
    index: int,
    *,
    active_catalog_id: str = "",
) -> dict[str, Any]:
    bbox = _element_bbox(element.get("bounding_box"))
    properties = element.get("properties")
    markup_type = _markup_type_context(element, active_catalog_id=active_catalog_id)
    context = {
        "id": str(element.get("id") or ""),
        "display_id": str(element.get("display_id") or ""),
        "creation_index": int(index),
        "created_sequence": _property_value(properties, "created_sequence"),
        "name": str(element.get("name") or element.get("label") or ""),
        "element_type": str(element.get("element_type") or "generic"),
        "type_namespace": markup_type["type_namespace"],
        "type_catalog_id": markup_type["type_catalog_id"],
        "type_id": markup_type["type_id"],
        "type_scope": markup_type["type_scope"],
        "type_display": markup_type["type_display"],
        "bbox": bbox,
        "parent_id": str(element.get("parent_id") or ""),
        "children_ids": [
            str(item or "") for item in list(element.get("children_ids") or [])
        ],
        "description_human": str(element.get("description_human") or "")[:400],
        "image_series_count": len(list(element.get("image_series") or [])),
    }
    context.update(build_project_element_visual_context(element))
    return context


def _markup_type_context(
    element: Mapping[str, Any],
    *,
    active_catalog_id: str,
) -> dict[str, str]:
    properties = element.get("properties") if isinstance(element.get("properties"), Mapping) else {}
    type_namespace = str(
        element.get("type_namespace") or properties.get("type_namespace") or ""
    ).strip()
    type_catalog_id = str(
        element.get("type_catalog_id") or properties.get("type_catalog_id") or ""
    ).strip()
    type_id = str(element.get("type_id") or properties.get("type_id") or "").strip()
    legacy = str(element.get("element_type") or "generic").strip() or "generic"
    if not type_catalog_id and not type_id:
        return {
            "type_namespace": "",
            "type_catalog_id": "",
            "type_id": "",
            "type_scope": "legacy",
            "type_display": legacy,
        }
    scope = "active" if type_catalog_id == str(active_catalog_id or "") else "foreign"
    display = f"{type_catalog_id}:{type_id}" if scope == "foreign" else type_id
    return {
        "type_namespace": type_namespace,
        "type_catalog_id": type_catalog_id,
        "type_id": type_id,
        "type_scope": scope,
        "type_display": display,
    }


def _feature_context_from_project(feature: Mapping[str, Any]) -> dict[str, Any]:
    geometry = feature.get("geometry") if isinstance(feature.get("geometry"), Mapping) else {}
    return {
        "id": str(feature.get("id") or ""),
        "kind": str(feature.get("kind") or ""),
        "owner_element_id": str(feature.get("owner_element_id") or ""),
        "bbox": _feature_bbox(geometry.get("bbox") if isinstance(geometry, Mapping) else {}),
        "description_human": str(feature.get("description_human") or "")[:300],
    }


def _feature_match_context_from_project(match: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": str(match.get("id") or ""),
        "feature_id": str(match.get("feature_id") or ""),
        "bbox": _feature_bbox(match.get("bbox")),
        "confidence": match.get("confidence", ""),
    }


def _edge_context_from_project(edge: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": str(edge.get("id") or ""),
        "source": _edge_endpoint_context(edge.get("source")),
        "target": _edge_endpoint_context(edge.get("target")),
        "edge_type": str(edge.get("edge_type") or ""),
        "description": str(edge.get("description") or "")[:400],
    }


def _edge_endpoint_context(value: object) -> dict[str, str]:
    endpoint = value if isinstance(value, Mapping) else {}
    return {
        "kind": str(endpoint.get("kind") or ""),
        "id": str(endpoint.get("id") or ""),
    }


def _edge_endpoint_in(
    value: object,
    element_ids: set[str],
    feature_ids: set[str],
) -> bool:
    endpoint = _edge_endpoint_context(value)
    if endpoint["kind"] == "element":
        return endpoint["id"] in element_ids
    if endpoint["kind"] == "feature":
        return endpoint["id"] in feature_ids
    return False


def _element_bbox(value: object) -> dict[str, int]:
    bbox = dict(value or {}) if isinstance(value, Mapping) else {}
    x1 = int(bbox.get("x1", bbox.get("x", 0)) or 0)
    y1 = int(bbox.get("y1", bbox.get("y", 0)) or 0)
    width = int(bbox.get("width", bbox.get("w", 0)) or 0)
    height = int(bbox.get("height", bbox.get("h", 0)) or 0)
    x2 = int(bbox.get("x2", x1 + width) or 0)
    y2 = int(bbox.get("y2", y1 + height) or 0)
    return {
        "x1": x1,
        "y1": y1,
        "x2": x2,
        "y2": y2,
        "w": width or max(0, x2 - x1),
        "h": height or max(0, y2 - y1),
    }


def _feature_bbox(value: object) -> dict[str, int]:
    bbox = dict(value or {}) if isinstance(value, Mapping) else {}
    x = int(bbox.get("x", bbox.get("x1", 0)) or 0)
    y = int(bbox.get("y", bbox.get("y1", 0)) or 0)
    w = int(bbox.get("w", bbox.get("width", 0)) or 0)
    h = int(bbox.get("h", bbox.get("height", 0)) or 0)
    return {"x": x, "y": y, "w": w, "h": h}


def _property_value(properties: object, key: str) -> str:
    if not isinstance(properties, Mapping):
        return ""
    return str(properties.get(key) or "")
