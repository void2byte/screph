from __future__ import annotations

import logging
import os
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict

from screen_selector.cv.markup_types import migrate_removed_gui_markup_type
from screen_selector.selector.application.relation_service import RelationService
from screen_selector.selector.application.markup_group_service import MarkupGroupService
from screen_selector.selector.domain.features import FeatureMatch, ImagePrimitiveFeature
from screen_selector.selector.domain.models import (
    EdgeEndpoint,
    EdgeType,
    ElementType,
    ScreenElement,
)
from screen_selector.selector.domain.geometry import GeometryV1
from screen_selector.selector.persistence.serializers import (
    feature_match_from_dict,
    image_annotation_entry_from_dict,
    image_primitive_feature_from_dict,
    markup_group_from_dict,
)
from screph_process.messages import translate

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ProjectDomainLoadResult:
    features_present: bool = False
    feature_matches_present: bool = False
    markup_groups_present: bool = False
    load_report: Dict[str, Any] | None = None


@dataclass
class ProjectDomainLoadReport:
    items_loaded: list[Dict[str, Any]]
    warnings: list[Dict[str, Any]]
    errors: list[Dict[str, Any]]
    reports: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def create(cls) -> "ProjectDomainLoadReport":
        return cls(items_loaded=[], warnings=[], errors=[])

    def loaded(self, kind: str, **context: Any) -> None:
        self.items_loaded.append(
            {
                "kind": str(kind or "item"),
                **{
                    key: value
                    for key, value in context.items()
                    if value not in ("", None, {}, [])
                },
            }
        )

    def warn(self, message: str, **context: Any) -> None:
        self.warnings.append(
            {
                "message": str(message or "warning"),
                **{
                    key: value
                    for key, value in context.items()
                    if value not in ("", None, {}, [])
                },
            }
        )

    def error(self, message: str, **context: Any) -> None:
        self.errors.append(
            {
                "message": str(message or "error"),
                **{
                    key: value
                    for key, value in context.items()
                    if value not in ("", None, {}, [])
                },
            }
        )

    def add_report(self, name: str, report: Dict[str, Any] | None) -> None:
        report_name = str(name or "").strip()
        if not report_name or not isinstance(report, dict) or not report:
            return
        self.reports[report_name] = dict(report)

    def to_dict(self) -> Dict[str, Any]:
        status = "ok"
        if self.errors:
            status = "failed" if not self.items_loaded else "partial"
        elif self.warnings:
            status = "partial"
        payload = {
            "status": status,
            "items_loaded_count": len(self.items_loaded),
            "items_loaded": list(self.items_loaded),
            "warnings_count": len(self.warnings),
            "warnings": list(self.warnings),
            "errors_count": len(self.errors),
            "errors": list(self.errors),
        }
        if self.reports:
            payload["reports_count"] = len(self.reports)
            payload["reports"] = dict(self.reports)
        return payload


class ProjectDomainPayloadLoader:
    """Loads project domain sections into the current canvas/runtime state."""

    def __init__(
        self,
        *,
        canvas_controller,
        features_data: Dict[str, ImagePrimitiveFeature],
        feature_matches_data: Dict[str, FeatureMatch],
        load_report: ProjectDomainLoadReport | None = None,
    ) -> None:
        self.canvas_controller = canvas_controller
        self.features_data = features_data
        self.feature_matches_data = feature_matches_data
        self.load_report = load_report or ProjectDomainLoadReport.create()

    def load(self, payload: Dict[str, Any]) -> ProjectDomainLoadResult:
        return ProjectDomainLoadResult(
            features_present=self.load_image_features(payload.get("image_features")),
            feature_matches_present=self.load_feature_matches(
                payload.get("feature_matches")
            ),
            markup_groups_present=self.load_markup_groups(
                payload.get("markup_groups")
            ),
            load_report=self.load_report.to_dict(),
        )

    def load_markup_groups(self, raw_groups: Any) -> bool:
        groups_map = getattr(self.canvas_controller, "markup_groups_map", None)
        if not isinstance(groups_map, dict):
            if raw_groups:
                self.load_report.error(
                    "markup_groups_target_map_missing",
                    count=len(raw_groups) if isinstance(raw_groups, list) else 0,
                )
            return bool(raw_groups)
        groups_map.clear()
        if raw_groups in (None, []):
            return False
        if not isinstance(raw_groups, list):
            self.load_report.error("markup_groups_payload_invalid", expected="list")
            return True
        service = MarkupGroupService(
            groups_map=groups_map,
            elements_map=getattr(self.canvas_controller, "elements_map", {}),
            features_map=getattr(self.canvas_controller, "features_map", {}),
        )
        for index, payload in enumerate(raw_groups):
            if not isinstance(payload, dict):
                self.load_report.error(
                    "markup_group_payload_invalid",
                    index=index,
                )
                continue
            try:
                group = markup_group_from_dict(payload)
                service.add(group)
            except Exception as exc:
                self.load_report.error(
                    "markup_group_load_failed",
                    index=index,
                    group_id=str(payload.get("id") or ""),
                    error=str(exc),
                )
                continue
            self.load_report.loaded("markup_group", id=group.id, index=index)
        return True

    def load_image_features(self, raw_features: Any) -> bool:
        features_present = isinstance(raw_features, list) and bool(raw_features)
        features_map = getattr(self.canvas_controller, "features_map", None)
        if not features_present:
            self._clear_map_if_present(features_map)
            return False

        logger.info("Found %s primitive image features in the file.", len(raw_features))
        if not isinstance(features_map, dict):
            logger.warning(
                "CanvasController has no features_map; image_features skipped."
            )
            self.load_report.warn(
                "image_features_target_map_missing",
                count=len(raw_features),
            )
            return True

        features_map.clear()
        for index, feature_data in enumerate(raw_features):
            if not isinstance(feature_data, dict):
                self.load_report.warn(
                    "image_feature_payload_invalid",
                    index=index,
                    expected="object",
                )
                continue
            try:
                feature = image_primitive_feature_from_dict(feature_data)
                if not self._reserve_or_assign_feature_display_id(
                    feature,
                    index=index,
                    features_map=features_map,
                ):
                    continue
                features_map[feature.id] = feature
                self.features_data[feature.id] = feature
                self.load_report.loaded(
                    "image_feature",
                    id=feature.id,
                    index=index,
                )
            except Exception as exc:
                logger.error("Error while processing an image feature: %s", exc)
                self.load_report.error(
                    "image_feature_load_failed",
                    index=index,
                    feature_id=str(feature_data.get("id") or ""),
                    error=str(exc),
                )
        return True

    def load_feature_matches(self, raw_matches: Any) -> bool:
        matches_present = isinstance(raw_matches, list) and bool(raw_matches)
        feature_matches_map = getattr(
            self.canvas_controller,
            "feature_matches_map",
            None,
        )
        if not matches_present:
            self._clear_map_if_present(feature_matches_map)
            return False

        logger.info("Found %s feature matches in the file.", len(raw_matches))
        if not isinstance(feature_matches_map, dict):
            logger.warning(
                "CanvasController has no feature_matches_map; "
                "feature_matches skipped."
            )
            self.load_report.warn(
                "feature_matches_target_map_missing",
                count=len(raw_matches),
            )
            return True

        feature_matches_map.clear()
        for index, match_data in enumerate(raw_matches):
            if not isinstance(match_data, dict):
                self.load_report.warn(
                    "feature_match_payload_invalid",
                    index=index,
                    expected="object",
                )
                continue
            try:
                match = feature_match_from_dict(match_data)
                feature_matches_map[match.id] = match
                self.feature_matches_data[match.id] = match
                self.load_report.loaded(
                    "feature_match",
                    id=match.id,
                    index=index,
                    feature_id=match.feature_id,
                )
            except Exception as exc:
                logger.error("Error while processing a feature match: %s", exc)
                self.load_report.error(
                    "feature_match_load_failed",
                    index=index,
                    match_id=str(match_data.get("id") or ""),
                    error=str(exc),
                )
        return True

    @staticmethod
    def _clear_map_if_present(mapping: Any) -> None:
        if not isinstance(mapping, dict):
            return
        try:
            mapping.clear()
        except Exception as exc:
            logger.debug("Could not clear domain mapping before load: %s", exc)

    @staticmethod
    def load_gui_elements(
        *,
        raw_elements: Any,
        graph_manager,
        elements_data: Dict[str, ScreenElement],
        uuid_to_numeric_id: Dict[str, int],
        numeric_id_to_uuid: Dict[int, str],
        json_id_to_uuid_map: Dict[str, str],
        resolve_series_image_path: Callable[[str], str],
        enrich_entry_from_manifest: Callable[[Any], None],
        merge_manifest_entries: Callable[[ScreenElement], None],
        load_report: ProjectDomainLoadReport | None = None,
    ) -> bool:
        if not raw_elements:
            logger.info("The file has no GUI element data.")
            return False
        if not isinstance(raw_elements, list):
            logger.warning("Invalid gui_elements format: a list was expected.")
            if load_report is not None:
                load_report.warn("gui_elements_payload_invalid", expected="list")
            return False

        logger.info("Found %s GUI elements in the file.", len(raw_elements))
        loaded_any = False
        for index, element_data in enumerate(raw_elements):
            if not isinstance(element_data, dict):
                if load_report is not None:
                    load_report.warn(
                        "gui_element_payload_invalid",
                        index=index,
                        expected="object",
                    )
                continue
            try:
                loaded = ProjectDomainPayloadLoader._load_gui_element(
                    element_data=element_data,
                    graph_manager=graph_manager,
                    elements_data=elements_data,
                    uuid_to_numeric_id=uuid_to_numeric_id,
                    numeric_id_to_uuid=numeric_id_to_uuid,
                    json_id_to_uuid_map=json_id_to_uuid_map,
                    resolve_series_image_path=resolve_series_image_path,
                    enrich_entry_from_manifest=enrich_entry_from_manifest,
                    merge_manifest_entries=merge_manifest_entries,
                    load_report=load_report,
                    index=index,
                )
                if loaded and load_report is not None:
                    load_report.loaded(
                        "gui_element",
                        id=str(element_data.get("id") or ""),
                        index=index,
                    )
                loaded_any = loaded_any or bool(loaded)
            except KeyError as exc:
                logger.error(
                    "Required field %s is missing in element data: %s",
                    exc,
                    element_data,
                )
                if load_report is not None:
                    load_report.error(
                        "gui_element_missing_required_field",
                        index=index,
                        element_id=str(element_data.get("id") or ""),
                        field=str(exc),
                    )
            except Exception as exc:
                logger.error(
                    "Error while processing element %s: %s",
                    element_data.get("id", "N/A"),
                    exc,
                )
                if load_report is not None:
                    load_report.error(
                        "gui_element_load_failed",
                        index=index,
                        element_id=str(element_data.get("id") or ""),
                        error=str(exc),
                    )
        return loaded_any

    @staticmethod
    def _load_gui_element(
        *,
        element_data: Dict[str, Any],
        graph_manager,
        elements_data: Dict[str, ScreenElement],
        uuid_to_numeric_id: Dict[str, int],
        numeric_id_to_uuid: Dict[int, str],
        json_id_to_uuid_map: Dict[str, str],
        resolve_series_image_path: Callable[[str], str],
        enrich_entry_from_manifest: Callable[[Any], None],
        merge_manifest_entries: Callable[[ScreenElement], None],
        load_report: ProjectDomainLoadReport | None = None,
        index: int = -1,
    ) -> bool:
        bbox_data = element_data.get("bounding_box", {})
        x1 = bbox_data.get("x1", bbox_data.get("x"))
        y1 = bbox_data.get("y1", bbox_data.get("y"))
        width = bbox_data.get("width")
        height = bbox_data.get("height")

        if None in [x1, y1, width, height]:
            logger.warning(
                "Skipped an element with incomplete bounding_box data: %s",
                element_data.get("id", "N/A"),
            )
            if load_report is not None:
                load_report.warn(
                    "gui_element_bounding_box_incomplete",
                    index=index,
                    element_id=str(element_data.get("id") or ""),
                )
            return False

        x2 = x1 + width
        y2 = y1 + height
        element_type, type_catalog_id, type_id = migrate_removed_gui_markup_type(
            element_data.get("element_type", "generic"),
            element_data.get("type_catalog_id", ""),
            element_data.get("type_id", ""),
        )
        element_type = ElementType.from_string(element_type)
        uuid_value = element_data.get("uuid_val", str(uuid.uuid4()))
        json_element_id = element_data.get("id")
        if json_element_id is not None:
            json_id_to_uuid_map[json_element_id] = uuid_value
        else:
            logger.warning(
                "Element has no 'id' in JSON, uuid: %s. Relations by children_ids "
                "may not be built for it.",
                uuid_value,
            )
            if load_report is not None:
                load_report.warn(
                    "gui_element_id_missing",
                    index=index,
                    uuid=str(uuid_value or ""),
                )

        image_series = ProjectDomainPayloadLoader._load_image_series_entries(
            raw_entries=element_data.get("image_series", []),
            element_id=str(json_element_id or ""),
            load_report=load_report,
        )
        screen_element = ScreenElement(
            x1=x1,
            y1=y1,
            x2=x2,
            y2=y2,
            id=json_element_id,
            uuid_val=uuid_value,
            display_id=element_data.get("display_id", json_element_id),
            name=element_data.get("name", f"Element_{uuid_value[:4]}"),
            element_type=element_type,
            description_human=element_data.get("description_human", ""),
            description_llm_prompt=element_data.get("description_llm_prompt", ""),
            ocr_text=element_data.get("ocr_text", ""),
            ocr_confidence=element_data.get("ocr_confidence", 0.0),
            parent_id=element_data.get("parent_id"),
            children_ids=element_data.get("children_ids", []),
            image_series=image_series,
            type_namespace=element_data.get("type_namespace", ""),
            type_catalog_id=type_catalog_id,
            type_id=type_id,
            properties=element_data.get("properties", {}),
        )
        for entry_index, entry in enumerate(
            getattr(screen_element, "image_series", []) or []
        ):
            image_path = getattr(entry, "image_path", "") or ""
            try:
                setattr(entry, "image_path", resolve_series_image_path(image_path))
            except Exception as exc:
                if load_report is not None:
                    load_report.warn(
                        "image_series_path_resolve_failed",
                        element_id=str(json_element_id or ""),
                        index=entry_index,
                        path=image_path,
                        error=str(exc),
                    )
            try:
                enrich_entry_from_manifest(entry)
            except Exception as exc:
                if load_report is not None:
                    load_report.warn(
                        "image_series_manifest_enrich_failed",
                        element_id=str(json_element_id or ""),
                        index=entry_index,
                        error=str(exc),
                    )
            if load_report is not None:
                ProjectDomainPayloadLoader._warn_unresolved_image_series_artifact(
                    entry=entry,
                    load_report=load_report,
                    element_id=str(json_element_id or ""),
                    index=entry_index,
                )
        try:
            merge_manifest_entries(screen_element)
        except Exception as exc:
            if load_report is not None:
                load_report.warn(
                    "gui_element_manifest_merge_failed",
                    element_id=str(json_element_id or ""),
                    error=str(exc),
                )

        geometry_payload = element_data.get("geometry")
        if not isinstance(geometry_payload, dict):
            raise ValueError("GUI element Geometry V1 payload is required.")
        screen_element.geometry_v1 = GeometryV1.from_payload(geometry_payload)

        numeric_id = graph_manager.add_element(screen_element)
        elements_data[uuid_value] = screen_element
        uuid_to_numeric_id[uuid_value] = numeric_id
        numeric_id_to_uuid[numeric_id] = uuid_value
        logger.debug(
            "Element added: ID=%s, UUID=%s, Name='%s'",
            numeric_id,
            uuid_value,
            screen_element.name,
        )
        return True

    @staticmethod
    def _load_image_series_entries(
        *,
        raw_entries: Any,
        element_id: str,
        load_report: ProjectDomainLoadReport | None,
    ) -> list[Any]:
        if not raw_entries:
            return []
        if not isinstance(raw_entries, list):
            if load_report is not None:
                load_report.warn(
                    "image_series_payload_invalid",
                    element_id=str(element_id or ""),
                    expected="list",
                )
            return []
        entries = []
        for index, entry_data in enumerate(raw_entries):
            if not isinstance(entry_data, dict):
                if load_report is not None:
                    load_report.warn(
                        "image_series_entry_payload_invalid",
                        element_id=str(element_id or ""),
                        index=index,
                        expected="object",
                    )
                continue
            try:
                entries.append(image_annotation_entry_from_dict(entry_data))
                if load_report is not None:
                    load_report.loaded(
                        "image_series_entry",
                        element_id=str(element_id or ""),
                        index=index,
                    )
            except Exception as exc:
                if load_report is not None:
                    load_report.error(
                        "image_series_entry_load_failed",
                        element_id=str(element_id or ""),
                        index=index,
                        error=str(exc),
                    )
        return entries

    @staticmethod
    def _warn_unresolved_image_series_artifact(
        *,
        entry: Any,
        load_report: ProjectDomainLoadReport,
        element_id: str,
        index: int,
    ) -> None:
        cv_run_id = str(getattr(entry, "cv_run_id", "") or "").strip()
        output_kind = str(getattr(entry, "output_kind", "") or "").strip()
        artifact_ref = str(getattr(entry, "artifact_ref", "") or "").strip()
        image_path = str(getattr(entry, "image_path", "") or "").strip()
        cv_metadata = getattr(entry, "cv_metadata", {}) or {}
        primary_artifact_ref = ""
        if isinstance(cv_metadata, dict):
            primary_artifact_ref = str(
                cv_metadata.get("primary_output_artifact_ref") or ""
            ).strip()
        image_exists = bool(image_path and os.path.exists(image_path))
        if not cv_run_id:
            return
        if artifact_ref or primary_artifact_ref or image_exists:
            return
        load_report.warn(
            "image_series_cv_artifact_unresolved",
            element_id=element_id,
            index=index,
            cv_run_id=cv_run_id,
            output_kind=output_kind,
            image_path=image_path,
        )

    @staticmethod
    def _remember_loaded_edge_pair(graph_manager, source_id: object, target_id: object) -> None:
        pairs = getattr(graph_manager, "_loaded_edge_pairs", None)
        if not isinstance(pairs, set):
            pairs = set()
            setattr(graph_manager, "_loaded_edge_pairs", pairs)
        pairs.add((str(source_id or ""), str(target_id or "")))

    @staticmethod
    def _has_loaded_edge_pair(graph_manager, source_id: object, target_id: object) -> bool:
        pairs = getattr(graph_manager, "_loaded_edge_pairs", None)
        if isinstance(pairs, set) and (str(source_id or ""), str(target_id or "")) in pairs:
            return True
        edge_objects = getattr(graph_manager, "edge_objects", None)
        if isinstance(edge_objects, dict):
            for edge in edge_objects.values():
                if (
                    getattr(edge, "source", None) == EdgeEndpoint.element(source_id)
                    and getattr(edge, "target", None) == EdgeEndpoint.element(target_id)
                ):
                    return True
        return False

    @staticmethod
    def _relation_service(graph_manager, features_map=None) -> RelationService:
        elements_map = getattr(graph_manager, "elements", {})
        if not isinstance(elements_map, dict):
            elements_map = {}
        return RelationService(
            graph_manager=graph_manager,
            elements_map=elements_map,
            features_map=features_map if isinstance(features_map, dict) else {},
            allow_unguarded_mutation=True,
        )

    @staticmethod
    def _create_graph_edge(
        *,
        graph_manager,
        source: EdgeEndpoint,
        target: EdgeEndpoint,
        edge_type: EdgeType,
        edge_id: object,
        description: object,
        properties: object,
        features_map=None,
    ):
        return ProjectDomainPayloadLoader._relation_service(
            graph_manager,
            features_map,
        ).create_edge(
            source=source,
            target=target,
            edge_type=edge_type,
            edge_id=str(edge_id or ""),
            description=str(description or ""),
            properties=dict(properties or {}) if isinstance(properties, dict) else {},
        )

    @staticmethod
    def load_graph_edges(
        *,
        graph_manager,
        raw_edges: Any,
        get_numeric_id_by_uuid: Callable[[str], int | None],
        load_report: ProjectDomainLoadReport | None = None,
        features_map: Dict[str, ImagePrimitiveFeature] | None = None,
    ) -> bool:
        if not raw_edges:
            logger.info("The file has no explicit relation data ('edges').")
            return False
        if not isinstance(raw_edges, list):
            logger.warning("Invalid relation data format: edges must be a list.")
            if load_report is not None:
                load_report.warn("edges_payload_invalid", expected="list")
            return False

        logger.info("Found %s relations in the file.", len(raw_edges))
        loaded_any = False
        for index, edge_data in enumerate(raw_edges):
            if not isinstance(edge_data, dict):
                if load_report is not None:
                    load_report.warn(
                        "edge_payload_invalid",
                        index=index,
                        expected="object",
                    )
                continue
            try:
                loaded = ProjectDomainPayloadLoader._load_graph_edge(
                    graph_manager=graph_manager,
                    edge_data=edge_data,
                    get_numeric_id_by_uuid=get_numeric_id_by_uuid,
                    load_report=load_report,
                    index=index,
                    features_map=features_map,
                )
                if loaded and load_report is not None:
                    load_report.loaded(
                        "edge",
                        id=str(edge_data.get("id") or ""),
                        index=index,
                    )
                loaded_any = loaded_any or bool(loaded)
            except KeyError as exc:
                logger.error(
                    "Required field %s is missing in relation data: %s",
                    exc,
                    edge_data,
                )
                if load_report is not None:
                    load_report.error(
                        "edge_missing_required_field",
                        index=index,
                        edge_id=str(edge_data.get("id") or ""),
                        field=str(exc),
                    )
            except Exception as exc:
                logger.error("Error while processing a relation: %s", exc)
                if load_report is not None:
                    load_report.error(
                        "edge_load_failed",
                        index=index,
                        edge_id=str(edge_data.get("id") or ""),
                        error=str(exc),
                    )
        return loaded_any

    @staticmethod
    def _load_graph_edge(
        *,
        graph_manager,
        edge_data: Dict[str, Any],
        get_numeric_id_by_uuid: Callable[[str], int | None],
        load_report: ProjectDomainLoadReport | None = None,
        index: int = -1,
        features_map: Dict[str, ImagePrimitiveFeature] | None = None,
    ) -> bool:
        edge_id = edge_data.get("id", str(uuid.uuid4()))
        edge_type = EdgeType.from_string(str(edge_data["edge_type"]))
        description = edge_data.get("description", "")
        properties = edge_data.get("properties", {})

        if any(
            key in edge_data
            for key in (
                "source_element_uuid",
                "target_element_uuid",
                "source_element_id",
                "target_element_id",
            )
        ):
            logger.error("edge_persistence_legacy_endpoint: edge=%s", edge_id)
            if load_report is not None:
                load_report.error(
                    "edge_persistence_legacy_endpoint",
                    index=index,
                    edge_id=str(edge_id or ""),
                    repair="replace legacy fields with source/target endpoint objects",
                )
            return False

        source_data = edge_data.get("source")
        target_data = edge_data.get("target")
        if not isinstance(source_data, dict) or not isinstance(target_data, dict):
            logger.error("edge_persistence_invalid_endpoint: edge=%s", edge_id)
            if load_report is not None:
                load_report.error(
                    "edge_persistence_invalid_endpoint",
                    index=index,
                    edge_id=str(edge_id or ""),
                )
            return False
        try:
            source = EdgeEndpoint(
                kind=source_data.get("kind", ""),
                id=source_data.get("id", ""),
            )
            target = EdgeEndpoint(
                kind=target_data.get("kind", ""),
                id=target_data.get("id", ""),
            )
        except (TypeError, ValueError) as exc:
            logger.error("edge_persistence_invalid_endpoint: edge=%s error=%s", edge_id, exc)
            if load_report is not None:
                load_report.error(
                    "edge_persistence_invalid_endpoint",
                    index=index,
                    edge_id=str(edge_id or ""),
                    error=str(exc),
                )
            return False

        created = ProjectDomainPayloadLoader._create_graph_edge(
            graph_manager=graph_manager,
            source=source,
            target=target,
            edge_type=edge_type,
            edge_id=edge_id,
            description=description,
            properties=properties,
            features_map=features_map,
        )
        if created is None:
            if load_report is not None:
                load_report.error(
                    "edge_endpoint_not_found",
                    index=index,
                    edge_id=str(edge_id or ""),
                    source=source_data,
                    target=target_data,
                )
            return False
        if getattr(source.kind, "value", source.kind) == "element" and getattr(target.kind, "value", target.kind) == "element":
            ProjectDomainPayloadLoader._remember_loaded_edge_pair(
                graph_manager,
                source.id,
                target.id,
            )
        return True

    def _reserve_or_assign_feature_display_id(
        self,
        feature: ImagePrimitiveFeature,
        *,
        index: int,
        features_map: Dict[str, ImagePrimitiveFeature],
    ) -> bool:
        graph_manager = getattr(self.canvas_controller, "graph_manager", None)
        allocator = getattr(graph_manager, "allocate_subject_numeric_id", None)
        reserver = getattr(graph_manager, "reserve_subject_numeric_id", None)
        if not callable(allocator) or not callable(reserver):
            logger.error(
                "ProjectDomainPayloadLoader: shared subject numeric id "
                "allocator is unavailable."
            )
            self.load_report.error(
                "subject_numeric_id_allocator_missing",
                index=index,
                feature_id=feature.id,
            )
            return False

        display_id = str(feature.display_id or "").strip()
        if display_id:
            if reserver(display_id):
                return True
            logger.error(
                "ProjectDomainPayloadLoader: duplicate or invalid feature "
                "display_id=%s feature_id=%s.",
                display_id,
                feature.id,
            )
            self.load_report.error(
                "image_feature_display_id_invalid",
                index=index,
                feature_id=feature.id,
                display_id=display_id,
            )
            return False

        occupied = {
            str(item.display_id)
            for item in features_map.values()
            if str(getattr(item, "display_id", "") or "").isdigit()
        }
        feature.display_id = allocator(occupied)
        logger.warning(
            "ProjectDomainPayloadLoader: assigned missing feature display id "
            "%s to %s.",
            feature.display_id,
            feature.id,
        )
        self.load_report.warn(
            "image_feature_display_id_assigned",
            index=index,
            feature_id=feature.id,
            display_id=feature.display_id,
        )
        return True

    @staticmethod
    def load_hierarchy_edges(
        *,
        graph_manager,
        elements_data: Dict[str, Any],
        json_id_to_uuid_map: Dict[str, str],
        get_numeric_id_by_uuid: Callable[[str], int | None],
        load_report: ProjectDomainLoadReport | None = None,
    ) -> bool:
        logger.info("Checking children_ids to infer hierarchical relations...")
        created_count = 0
        # The writer persists both hierarchy indexes and typed Edge objects.
        # Their first consistent occurrence is one fact, not a lost duplicate.
        explicit_hierarchy_pairs = {
            (edge.source.id, edge.target.id)
            for edge in graph_manager.edge_objects.values()
            if edge.edge_type == EdgeType.HIERARCHY and edge.is_element_pair
        }
        seen_memberships: set[tuple[str, str]] = set()
        for parent_uuid, parent_element in elements_data.items():
            children_ids = getattr(parent_element, "children_ids", []) or []
            if not children_ids:
                continue
            parent_numeric_id = get_numeric_id_by_uuid(parent_uuid)
            if parent_numeric_id is None:
                logger.warning(
                    "numeric_id not found for parent element UUID %s "
                    "while creating a hierarchical relation.",
                    parent_uuid,
                )
                if load_report is not None:
                    load_report.warn(
                        "hierarchy_parent_numeric_id_missing",
                        parent_uuid=str(parent_uuid or ""),
                    )
                continue

            for child_json_id in children_ids:
                child_uuid = json_id_to_uuid_map.get(child_json_id)
                if not child_uuid:
                    logger.warning(
                        "UUID not found for child element with JSON ID: '%s' "
                        "while creating a hierarchical relation from parent UUID %s.",
                        child_json_id,
                        parent_uuid,
                    )
                    if load_report is not None:
                        load_report.warn(
                            "hierarchy_child_uuid_missing",
                            parent_uuid=str(parent_uuid or ""),
                            child_json_id=str(child_json_id or ""),
                        )
                    continue
                child_numeric_id = get_numeric_id_by_uuid(child_uuid)
                if child_numeric_id is None:
                    logger.warning(
                        "numeric_id not found for child element UUID %s "
                        "(JSON ID: %s) while creating a hierarchical relation "
                        "from parent UUID %s.",
                        child_uuid,
                        child_json_id,
                        parent_uuid,
                    )
                    if load_report is not None:
                        load_report.warn(
                            "hierarchy_child_numeric_id_missing",
                            parent_uuid=str(parent_uuid or ""),
                            child_uuid=str(child_uuid or ""),
                            child_json_id=str(child_json_id or ""),
                        )
                    continue
                pair = (str(parent_numeric_id), str(child_numeric_id))
                duplicate_membership = pair in seen_memberships
                seen_memberships.add(pair)
                if (not duplicate_membership and pair in explicit_hierarchy_pairs
                        and str(graph_manager.elements[pair[1]].parent_id or "") == pair[0]):
                    continue
                if ProjectDomainPayloadLoader._has_loaded_edge_pair(
                    graph_manager,
                    parent_numeric_id,
                    child_numeric_id,
                ):
                    logger.info(
                        "Skipping inferred hierarchy edge %s -> %s: a relation "
                        "for this pair is already loaded.",
                        parent_numeric_id,
                        child_numeric_id,
                    )
                    if load_report is not None:
                        load_report.warn(
                            "hierarchy_edge_duplicate_pair_skipped",
                            parent_uuid=str(parent_uuid or ""),
                            child_uuid=str(child_uuid or ""),
                            source_id=str(parent_numeric_id or ""),
                            target_id=str(child_numeric_id or ""),
                        )
                    continue
                edge_id = str(uuid.uuid4())
                ProjectDomainPayloadLoader._create_graph_edge(
                    graph_manager=graph_manager,
                    source=EdgeEndpoint.element(parent_numeric_id),
                    target=EdgeEndpoint.element(child_numeric_id),
                    edge_type=EdgeType.HIERARCHY,
                    edge_id=edge_id,
                    description=translate("SelectorMessages", "Иерархическая связь (выведенная)"),
                    properties={},
                )
                ProjectDomainPayloadLoader._remember_loaded_edge_pair(
                    graph_manager,
                    parent_numeric_id,
                    child_numeric_id,
                )
                logger.debug(
                    "Hierarchical relation added: ID=%s, ParentUUID=%s "
                    "(NumericID=%s) -> ChildJSON_ID='%s' "
                    "(ChildUUID=%s, NumericID=%s)",
                    edge_id,
                    parent_uuid,
                    parent_numeric_id,
                    child_json_id,
                    child_uuid,
                    child_numeric_id,
                )
                created_count += 1
                if load_report is not None:
                    load_report.loaded(
                        "hierarchy_edge",
                        edge_id=edge_id,
                        parent_uuid=str(parent_uuid or ""),
                        child_uuid=str(child_uuid or ""),
                    )

        if created_count > 0:
            logger.info(
                "Created %s hierarchical relations based on children_ids.",
                created_count,
            )
            return True
        logger.info(
            "Hierarchical relations based on children_ids were not created "
            "(either the children_ids are empty or the elements were not found)."
        )
        return False
