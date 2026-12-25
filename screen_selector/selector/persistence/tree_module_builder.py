from __future__ import annotations

import copy
import datetime
import hashlib
import json
import logging
from pathlib import Path
from typing import Any, Dict, Iterable, List

from screen_selector.selector.persistence.serializers import (
    PROJECT_JSON_ROLE_CANONICAL,
    PROJECT_JSON_ROLE_TREE_MODULE,
    PROJECT_SCHEMA_VERSION,
    PROJECT_TREE_MODULE_SCHEMA_VERSION,
    PROJECT_TREE_MODULE_SCHEMA_URI,
    edge_to_dict,
    feature_match_to_dict,
    image_primitive_feature_to_dict,
    screen_element_to_dict,
)
from screen_selector.selector.persistence.mode_package_refs import (
    collect_mode_package_refs_from_elements,
)
from screen_selector.selector.application.feature_operation_history import (
    compact_feature_operation_history,
)
from screen_selector.selector.persistence.feature_issue_projection import (
    feature_issue_projection_from_payload,
)
from screen_selector.selector.domain.models import Edge, EdgeType, ScreenElement
from screen_selector.selector.domain.features import FeatureMatch, ImagePrimitiveFeature
from screen_selector.selector.persistence.tree_module_models import (
    TreeModuleBuildError,
    TreeModuleBuildResult,
    TreeModuleDefinition,
)
from screph_process.messages import translate

logger = logging.getLogger(__name__)


class TreeModuleBuilder:
    """Builds a compact derived JSON payload for one element subtree."""

    TREE_HASH_ALGORITHM = "screph-tree-hash-v1"

    def build_from_canvas(
        self,
        *,
        canvas_controller,
        definition: TreeModuleDefinition,
        project_json_path: str,
        artifact_root_ref: str,
        coordinate_contract: Dict[str, Any] | None = None,
        source_images: List[Dict[str, Any]] | None = None,
        cv_section: Dict[str, Any] | None = None,
    ) -> TreeModuleBuildResult:
        elements_map = getattr(canvas_controller, "elements_map", {})
        edges_map = getattr(canvas_controller, "edges_map", {})
        features_map = getattr(canvas_controller, "features_map", {})
        feature_matches_map = getattr(canvas_controller, "feature_matches_map", {})
        payload = {
            "gui_elements": [
                screen_element_to_dict(element)
                for element in _sorted_values(elements_map)
                if isinstance(element, ScreenElement)
            ],
            "edges": [
                edge_to_dict(edge)
                for edge in _sorted_values(edges_map)
                if isinstance(edge, Edge)
            ],
            "image_features": [
                image_primitive_feature_to_dict(feature)
                for feature in _sorted_values(features_map)
                if isinstance(feature, ImagePrimitiveFeature)
            ],
            "feature_matches": [
                feature_match_to_dict(match)
                for match in _sorted_values(feature_matches_map)
                if isinstance(match, FeatureMatch)
            ],
            "feature_operation_history": compact_feature_operation_history(
                getattr(canvas_controller, "feature_operation_history", None)
            ),
            "coordinate_contract": dict(coordinate_contract or {}),
            "source_images": list(source_images or []),
            "cv": dict(cv_section or {}),
        }
        return self.build_from_project_payload(
            payload=payload,
            definition=definition,
            project_json_path=project_json_path,
            artifact_root_ref=artifact_root_ref,
        )

    def build_from_project_payload(
        self,
        *,
        payload: Dict[str, Any],
        definition: TreeModuleDefinition,
        project_json_path: str,
        artifact_root_ref: str,
    ) -> TreeModuleBuildResult:
        root_id = str(definition.root_element_id or "").strip()
        if not root_id:
            raise TreeModuleBuildError(
                "Tree module root element id is empty.",
                user_message=translate("SelectorMessages", "Не выбран корневой элемент для модуля."),
            )

        elements = _dicts_by_id(payload.get("gui_elements"))
        if root_id not in elements:
            raise TreeModuleBuildError(
                f"Tree module root element is missing: {root_id}",
                user_message=(
                    translate(
                        "SelectorMessages",
                        "Корневой элемент модуля не найден в текущем проекте.",
                    )
                ),
                details={"root_element_id": root_id},
            )

        edges = list(_iter_dicts(payload.get("edges")))
        descendants = self._subtree_ids(root_id, elements, edges)
        selected = set(descendants)
        selected_elements = [copy.deepcopy(elements[item]) for item in descendants]
        features = _dicts_by_id(payload.get("image_features"))
        selected_features = self._selected_features(
            payload.get("image_features"),
            selected,
        )
        selected_feature_ids = {
            str(feature.get("id") or "")
            for feature in selected_features
            if str(feature.get("id") or "")
        }
        selected_refs = {("element", element_id) for element_id in selected}
        selected_refs.update(
            ("feature", feature_id) for feature_id in selected_feature_ids
        )

        internal_relations: list[Dict[str, Any]] = []
        boundary_relations: list[Dict[str, Any]] = []
        for edge in sorted(edges, key=_edge_sort_key):
            source = _edge_endpoint(edge, "source")
            target = _edge_endpoint(edge, "target")
            source_ref = (str(source.get("kind") or ""), str(source.get("id") or ""))
            target_ref = (str(target.get("kind") or ""), str(target.get("id") or ""))
            source_inside = source_ref in selected_refs
            target_inside = target_ref in selected_refs
            if source_inside and target_inside:
                internal_relations.append(self._relation_payload(edge))
            elif source_inside or target_inside:
                inside_endpoint = source if source_inside else target
                outside_endpoint = target if source_inside else source
                outside_id = str(outside_endpoint.get("id") or "")
                outside_kind = str(outside_endpoint.get("kind") or "")
                boundary_relations.append(
                    self._boundary_relation_payload(
                        edge,
                        elements=elements,
                        inside_endpoint=inside_endpoint,
                        outside_endpoint=outside_endpoint,
                        outside_object=(
                            elements.get(outside_id, {})
                            if outside_kind == "element"
                            else features.get(outside_id, {})
                        ),
                        direction="outgoing" if source_inside else "incoming",
                    )
                )

        selected_matches = [
            copy.deepcopy(match)
            for match in _iter_dicts(payload.get("feature_matches"))
            if self._feature_match_inside(match, selected_feature_ids)
        ]
        assets = self._collect_assets(selected_elements, selected_features)
        mode_package_refs = collect_mode_package_refs_from_elements(selected_elements)
        feature_issue_projection = feature_issue_projection_from_payload(
            payload,
            feature_ids=selected_feature_ids,
        )
        root_element = elements[root_id]
        root_path = self._root_path(root_id, elements)
        asset_mode = str(definition.asset_mode or "refs_only")
        if asset_mode not in {"refs_only", "self_contained"}:
            raise TreeModuleBuildError(
                f"Unsupported tree module asset_mode: {asset_mode}",
                user_message=translate(
                    "SelectorMessages",
                    "Неподдерживаемый режим ассетов для модуля дерева.",
                ),
                details={"asset_mode": asset_mode},
            )
        normalized_for_hash = {
            "elements": selected_elements,
            "relations": internal_relations,
            "boundary_relations": boundary_relations,
            "image_features": selected_features,
            "feature_matches": selected_matches,
        }
        tree_hash = self._tree_hash(normalized_for_hash)
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        project_path = Path(str(project_json_path or ""))
        module_json_ref = (
            f"{artifact_root_ref}/modules/{definition.module_slug}/module.json"
            if artifact_root_ref
            else f"modules/{definition.module_slug}/module.json"
        )
        class_file_ref = (
            f"{artifact_root_ref}/modules/{definition.module_slug}/{definition.class_name}.py"
            if artifact_root_ref
            else f"modules/{definition.module_slug}/{definition.class_name}.py"
        )
        module_payload: Dict[str, Any] = {
            "$schema": PROJECT_TREE_MODULE_SCHEMA_URI,
            "json_role": PROJECT_JSON_ROLE_TREE_MODULE,
            "schema_version": PROJECT_TREE_MODULE_SCHEMA_VERSION,
            "producer": "Screph",
            "created_at": now,
            "updated_at": now,
            "source_project": {
                "ref": project_path.name,
                "sha256": _sha256_file(project_path),
                "json_role": PROJECT_JSON_ROLE_CANONICAL,
                "schema_version": PROJECT_SCHEMA_VERSION,
            },
            "module": {
                "id": definition.module_id,
                "slug": definition.module_slug,
                "name": definition.name,
                "class_name": definition.class_name,
                "root_element_id": root_id,
                "root_element_name": str(root_element.get("name") or ""),
                "tree_hash": tree_hash,
                "description": definition.description,
            },
            "slice_policy": {
                "root_mode": "hierarchy_descendants",
                "include_internal_relations": True,
                "external_relation_mode": "boundary_refs_only",
                "include_features": "owned_by_subtree_elements",
                "include_feature_matches": "only_if_all_features_in_slice",
                "asset_mode": asset_mode,
            },
            "build": {
                "builder_version": "0.1.0",
                "built_from": "canonical_normalized_snapshot",
                "tree_hash_algorithm": self.TREE_HASH_ALGORITHM,
                "created_by_action": "info_panel_context_menu",
            },
            "project_documents": {
                "canonical_project_ref": project_path.name,
                "artifact_root": artifact_root_ref,
                "module_json_ref": module_json_ref,
                "class_file_ref": class_file_ref,
            },
            "coordinate_contract": copy.deepcopy(
                payload.get("coordinate_contract") or {}
            ),
            "source_images": copy.deepcopy(payload.get("source_images") or []),
            "module_context": {
                "root_path": root_path,
                "element_count": len(selected_elements),
                "feature_count": len(selected_features),
                "relation_count": len(internal_relations),
                "boundary_relation_count": len(boundary_relations),
                "feature_issue_summary": copy.deepcopy(
                    feature_issue_projection.get("feature_issue_summary") or {}
                ),
                "mode_package_refs": mode_package_refs,
            },
            "elements": selected_elements,
            "relations": internal_relations,
            "boundary_relations": boundary_relations,
            "image_features": selected_features,
            "feature_issues": copy.deepcopy(
                feature_issue_projection.get("feature_issues") or []
            ),
            "feature_matches": selected_matches,
            "feature_operation_history": compact_feature_operation_history(
                payload.get("feature_operation_history")
            ),
            "cv": copy.deepcopy(payload.get("cv") or {}),
            "assets": assets,
        }
        return TreeModuleBuildResult(
            payload=_drop_empty(
                module_payload,
                preserve={"coordinate_contract", "relations", "boundary_relations"},
            ),
            tree_hash=tree_hash,
            subtree_element_ids=descendants,
            internal_relation_count=len(internal_relations),
            boundary_relation_count=len(boundary_relations),
        )

    def _subtree_ids(
        self,
        root_id: str,
        elements: Dict[str, Dict[str, Any]],
        edges: list[Dict[str, Any]],
    ) -> list[str]:
        adjacency: Dict[str, list[str]] = {element_id: [] for element_id in elements}
        for edge in edges:
            edge_type = str(edge.get("edge_type") or edge.get("relation_type") or "")
            if edge_type != EdgeType.HIERARCHY.value:
                continue
            source = _edge_endpoint(edge, "source")
            target = _edge_endpoint(edge, "target")
            if source.get("kind") != "element" or target.get("kind") != "element":
                raise TreeModuleBuildError(
                    "Hierarchy relation has non-element endpoint.",
                    user_message=translate(
                        "SelectorMessages",
                        "Иерархическая связь содержит признак вместо элемента.",
                    ),
                )
            source_id = str(source.get("id") or "")
            target_id = str(target.get("id") or "")
            if source_id and target_id and source_id in adjacency:
                adjacency.setdefault(source_id, []).append(target_id)
        for element_id, element in elements.items():
            for child_id in list(element.get("children_ids") or []):
                child_id = str(child_id or "")
                if child_id and child_id not in adjacency.setdefault(element_id, []):
                    adjacency[element_id].append(child_id)

        result: list[str] = []
        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(element_id: str) -> None:
            if element_id in visiting:
                raise TreeModuleBuildError(
                    f"Hierarchy cycle detected at {element_id}",
                    user_message=(
                        translate(
                            "SelectorMessages",
                            "В иерархии элементов найден цикл. Модуль не создан.",
                        )
                    ),
                    details={"element_id": element_id},
                )
            if element_id in visited:
                return
            if element_id not in elements:
                raise TreeModuleBuildError(
                    f"Hierarchy references missing element: {element_id}",
                    user_message=(
                        translate(
                            "SelectorMessages",
                            "Иерархия элементов содержит ссылку на отсутствующий элемент. "
                            "Модуль не создан.",
                        )
                    ),
                    details={"element_id": element_id},
                )
            visiting.add(element_id)
            visited.add(element_id)
            result.append(element_id)
            for child_id in sorted(set(adjacency.get(element_id, []))):
                visit(child_id)
            visiting.remove(element_id)

        visit(root_id)
        return result

    @staticmethod
    def _relation_payload(edge: Dict[str, Any]) -> Dict[str, Any]:
        relation = {
            "id": str(edge.get("id") or ""),
            "source": copy.deepcopy(_edge_endpoint(edge, "source")),
            "target": copy.deepcopy(_edge_endpoint(edge, "target")),
            "relation_type": str(edge.get("edge_type") or edge.get("relation_type") or ""),
            "description": str(edge.get("description") or ""),
            "properties": copy.deepcopy(edge.get("properties") or {}),
        }
        if relation["relation_type"] == EdgeType.HIERARCHY.value:
            relation["derived_index"] = {
                "parent_id": relation["source"]["id"],
                "child_id": relation["target"]["id"],
            }
        return _drop_empty(relation)

    def _boundary_relation_payload(
        self,
        edge: Dict[str, Any],
        *,
        elements: Dict[str, Dict[str, Any]],
        inside_endpoint: Dict[str, Any],
        outside_endpoint: Dict[str, Any],
        outside_object: Dict[str, Any],
        direction: str,
    ) -> Dict[str, Any]:
        outside_id = str(outside_endpoint.get("id") or "")
        outside_kind = str(outside_endpoint.get("kind") or "")
        return _drop_empty(
            {
                "relation_id": str(edge.get("id") or ""),
                "relation_type": str(
                    edge.get("edge_type") or edge.get("relation_type") or ""
                ),
                "inside_endpoint": copy.deepcopy(inside_endpoint),
                "outside_endpoint": copy.deepcopy(outside_endpoint),
                "outside_endpoint_ref": _drop_empty(
                    {
                        "kind": outside_kind,
                        "id": outside_id,
                        "name": str(outside_object.get("name") or ""),
                        "path_hint": (
                            self._root_path(outside_id, elements)
                            if outside_kind == "element"
                            else ""
                        ),
                    }
                ),
                "direction": direction,
                "reason": "endpoint_outside_subtree",
                "description": str(edge.get("description") or ""),
            }
        )

    @staticmethod
    def _selected_features(raw_features: Any, selected_ids: set[str]) -> list[Dict[str, Any]]:
        result = []
        for feature in _iter_dicts(raw_features):
            owner = str(feature.get("owner_element_id") or "")
            if owner in selected_ids:
                result.append(copy.deepcopy(feature))
        return sorted(result, key=lambda item: str(item.get("id") or ""))

    @staticmethod
    def _feature_match_inside(match: Dict[str, Any], feature_ids: set[str]) -> bool:
        candidate_ids = [
            str(match.get("feature_id") or ""),
            str(match.get("source_feature_id") or ""),
            str(match.get("target_feature_id") or ""),
        ]
        candidate_ids = [item for item in candidate_ids if item]
        if not candidate_ids:
            return False
        return all(item in feature_ids for item in candidate_ids)

    @staticmethod
    def _collect_assets(
        elements: Iterable[Dict[str, Any]],
        features: Iterable[Dict[str, Any]],
    ) -> list[Dict[str, Any]]:
        assets: list[Dict[str, Any]] = []
        seen: set[str] = set()

        def add(owner: str, asset: Dict[str, Any]) -> None:
            ref = str(asset.get("artifact_ref") or asset.get("ref") or asset.get("path") or "")
            if not ref or ref in seen:
                return
            seen.add(ref)
            payload = copy.deepcopy(asset)
            payload.setdefault("owner", owner)
            assets.append(payload)

        for element in elements:
            element_id = str(element.get("id") or "")
            for index, entry in enumerate(_iter_dicts(element.get("image_series"))):
                for asset in _iter_dicts(entry.get("assets")):
                    add(f"elements[{element_id}].image_series[{index}]", asset)
        for feature in features:
            feature_id = str(feature.get("id") or "")
            for asset in _iter_dicts(feature.get("assets")):
                add(f"image_features[{feature_id}]", asset)
        return assets

    @staticmethod
    def _root_path(
        element_id: str,
        elements: Dict[str, Dict[str, Any]] | None,
    ) -> list[str]:
        if not elements or element_id not in elements:
            return [element_id] if element_id else []
        path: list[str] = []
        seen: set[str] = set()
        current = element_id
        while current and current in elements and current not in seen:
            seen.add(current)
            element = elements[current]
            path.append(str(element.get("name") or element.get("id") or current))
            current = str(element.get("parent_id") or "")
        return list(reversed(path))

    @classmethod
    def _tree_hash(cls, payload: Dict[str, Any]) -> str:
        normalized = _stable(payload)
        raw = json.dumps(
            normalized,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _iter_dicts(value: Any) -> Iterable[Dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _dicts_by_id(value: Any) -> Dict[str, Dict[str, Any]]:
    result = {}
    for item in _iter_dicts(value):
        item_id = str(item.get("id") or "")
        if item_id:
            result[item_id] = copy.deepcopy(item)
    return result


def _edge_sort_key(edge: Dict[str, Any]) -> tuple[str, str, str]:
    source = _edge_endpoint(edge, "source")
    target = _edge_endpoint(edge, "target")
    return (
        f"{source.get('kind', '')}:{source.get('id', '')}",
        f"{target.get('kind', '')}:{target.get('id', '')}",
        str(edge.get("id") or ""),
    )


def _edge_endpoint(edge: Dict[str, Any], key: str) -> Dict[str, Any]:
    endpoint = edge.get(key)
    if not isinstance(endpoint, dict):
        raise TreeModuleBuildError(
            f"Relation {edge.get('id', '')} has invalid {key} endpoint.",
            user_message=translate(
                "SelectorMessages",
                "Связь содержит некорректную конечную точку.",
            ),
            details={"edge_id": str(edge.get("id") or ""), "endpoint": key},
        )
    kind = str(endpoint.get("kind") or "")
    endpoint_id = str(endpoint.get("id") or "")
    if kind not in {"element", "feature"} or not endpoint_id:
        raise TreeModuleBuildError(
            f"Relation {edge.get('id', '')} has unsupported {key} endpoint.",
            user_message=translate("SelectorMessages", "Связь содержит неподдерживаемый субъект."),
            details={"edge_id": str(edge.get("id") or ""), "endpoint": key},
        )
    return {"kind": kind, "id": endpoint_id}


def _sorted_values(mapping: Any) -> list[Any]:
    if not isinstance(mapping, dict):
        return []
    return [
        mapping[key]
        for key in sorted(mapping.keys(), key=lambda item: str(item or ""))
    ]


def _drop_empty(
    value: Dict[str, Any],
    *,
    preserve: set[str] | None = None,
) -> Dict[str, Any]:
    keep = preserve or set()
    return {
        key: item
        for key, item in value.items()
        if key in keep or item not in (None, "", [], {})
    }


def _stable(value: Any) -> Any:
    volatile = {"created_at", "updated_at", "last_validated_at", "freshness"}
    if isinstance(value, dict):
        return {
            str(key): _stable(item)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
            if str(key) not in volatile
        }
    if isinstance(value, list):
        normalized = [_stable(item) for item in value]
        return sorted(
            normalized,
            key=lambda item: json.dumps(
                item,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ),
        )
    return value


def _sha256_file(path: Path) -> str:
    try:
        if path and path.exists():
            return hashlib.sha256(path.read_bytes()).hexdigest()
    except Exception:
        logger.debug("Could not hash project file %s", path, exc_info=True)
    return ""
