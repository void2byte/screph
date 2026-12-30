from __future__ import annotations

import logging
from copy import deepcopy
from dataclasses import dataclass
from functools import cached_property
from typing import Any, Dict, List

from screen_selector.selector.domain.features import FeatureMatch, ImagePrimitiveFeature
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.models import Edge, ImageAnnotationEntry, ScreenElement
from screen_selector.selector.domain.markup_groups import MarkupGroup
from screen_selector.cv.result_store.contracts import ResultManifest
from project_core.storage import ArtifactStore
from screen_selector.selector.persistence.cv_artifact_importer import (
    CvArtifactImportContext,
    CvArtifactImporter,
)
from screen_selector.selector.persistence.feature_artifact_writer import (
    FeatureArtifactWriter,
)
from screen_selector.selector.persistence.image_series_artifact_writer import (
    ImageSeriesArtifactWriter,
)
from screen_selector.selector.persistence.project_cv_store import ManifestIndex, load_result_manifest
from screen_selector.selector.persistence.serializers import (
    FEATURE_SCHEMA_VERSION,
    edge_to_dict,
    feature_match_to_dict,
    image_annotation_entry_to_dict,
    image_primitive_feature_to_dict,
    markup_group_to_dict,
    screen_element_to_dict,
)
from screen_selector.selector.persistence.write_report import WriteReport
from screen_selector.selector.persistence.source_publication import SourcePublication
from screen_selector.selector.persistence.feature_artifact_preserver import preserve_feature_artifacts

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ProjectDomainPayload:
    sections: Dict[str, Any]
    regions: Dict[str, Any]
    manifest: ResultManifest
    write_report: Dict[str, Any]


def write_feature_artifact_projection(
    *,
    canvas_controller,
    feature_obj: ImagePrimitiveFeature,
    feature_data: Dict[str, Any],
    artifact_dir_name: str,
    artifact_store: ArtifactStore,
    source_image_hash: str = "",
    settings_context: str = "DataManager.feature_artifact",
    producer: str = "data_manager.feature",
    report_out: Dict[str, Any] | None = None,
) -> bool:
    writer = FeatureArtifactWriter(
        canvas_controller=canvas_controller,
        artifact_dir_name=artifact_dir_name,
        artifact_store=artifact_store,
        save_profile_payload={},
        include_assets=True,
        include_summary=True,
        settings_context=settings_context,
        producer=producer,
    )
    result = writer.write_projection(
        feature_obj,
        feature_data,
        source_image_hash=source_image_hash,
    )
    if report_out is not None:
        report_out.update(writer.write_report.to_dict())
    return result


class ProjectDomainPayloadBuilder:
    """Builds canonical project domain sections from the current canvas state."""

    def __init__(
        self,
        *,
        canvas_controller,
        artifact_dir_name: str,
        artifact_store: ArtifactStore,
        source_image_hash: str = "",
        source_images: List[Dict[str, Any]] | None = None,
        base_screenshot_rel_path: str = "",
        capture_context: Dict[str, Any] | None = None,
        source_publication: SourcePublication | None = None,
        source_project_dir: str = "",
        source_artifact_root_rel: str = "",
        check_current=None,
    ) -> None:
        self.canvas_controller = canvas_controller
        self.artifact_dir_name = str(artifact_dir_name or "")
        self.artifact_store = artifact_store
        self.source_image_hash = str(source_image_hash or "")
        self.source_images = list(source_images or [])
        self.base_screenshot_rel_path = str(base_screenshot_rel_path or "")
        self.capture_context = dict(capture_context or {})
        self.source_publication = source_publication
        self.source_project_dir = source_project_dir
        self.source_artifact_root_rel = source_artifact_root_rel
        self.check_current = check_current
        self.regions: Dict[str, Any] = {}
        self.manifest = ResultManifest(
            schema_version=3,
            metadata={"artifact_root": self.artifact_dir_name, "producer": "Screph"},
        )
        self.selection_ids: set[str] = set()
        self.run_ids: set[str] = set()
        self.retained_references: frozenset[str] = frozenset()
        self.write_report = WriteReport.create()

    def build(self) -> ProjectDomainPayload:
        from screen_selector.cv.reference_assets import preserve_reference_inventory
        self.retained_references = preserve_reference_inventory(
            source_project_dir=self.source_project_dir,
            source_artifact_root_rel=self.source_artifact_root_rel,
            destination_store=self.artifact_store, write_report=self.write_report,
            check_current=self.check_current)
        sections = {
            "gui_elements": self._build_gui_elements(),
            "feature_schema_version": FEATURE_SCHEMA_VERSION,
            "feature_schema_version_numeric": 2,
            "image_features": self._build_image_features(),
            "markup_groups": self._build_markup_groups(),
            "feature_match_schema_version": 1,
            "feature_matches": self._build_feature_matches(),
            "edges": self._build_edges(),
            "canvas_object_state": (
                self.canvas_controller.project_canvas_object_state()
            ),
            "canvas_layer_state": (
                self.canvas_controller.project_canvas_layer_state()
            ),
        }
        calibration = getattr(self.canvas_controller, "camera_calibration_project_service", None)
        if calibration is not None:
            sections["camera_calibration_library"] = calibration.snapshot()
        tree_modules_getter = getattr(
            self.canvas_controller,
            "tree_modules_for_project",
            None,
        )
        if callable(tree_modules_getter):
            tree_modules = [
                dict(entry)
                for entry in list(tree_modules_getter() or [])
                if isinstance(entry, dict)
            ]
            if tree_modules:
                sections["tree_modules"] = tree_modules
        history_getter = getattr(
            self.canvas_controller,
            "feature_operation_history_for_project",
            None,
        )
        if callable(history_getter):
            history = list(history_getter() or [])
            if history:
                sections["feature_operation_history"] = history
        return ProjectDomainPayload(
            sections=sections,
            regions=self.regions,
            manifest=self.manifest,
            write_report=self.write_report.to_dict(),
        )

    def _build_markup_groups(self) -> List[Dict[str, Any]]:
        groups_map = getattr(self.canvas_controller, "markup_groups_map", None)
        if not isinstance(groups_map, dict):
            return []
        groups = []
        for group in groups_map.values():
            if not isinstance(group, MarkupGroup):
                self.write_report.error(
                    "markup_group_value_invalid",
                    group_id=str(getattr(group, "id", "") or ""),
                )
                continue
            groups.append(markup_group_to_dict(group))
        return groups

    def _build_gui_elements(self) -> List[Dict[str, Any]]:
        gui_elements: List[Dict[str, Any]] = []
        elements_map = getattr(self.canvas_controller, "elements_map", None)
        if not isinstance(elements_map, dict):
            return gui_elements

        for element_obj in elements_map.values():
            if self.check_current is not None:
                self.check_current()
            if not isinstance(element_obj, ScreenElement):
                continue
            # Artifact importers normalize series payloads in place. Keep
            # those publication projections out of live state and history.
            element_obj = deepcopy(element_obj)
            element_data = screen_element_to_dict(element_obj)
            from screen_selector.cv.reference_assets import preserve_binding_references
            preserve_binding_references((element_data.get("properties") or {}).get("cv_compute_binding"),
                source_project_dir=self.source_project_dir,
                source_artifact_root_rel=self.source_artifact_root_rel,
                destination_store=self.artifact_store, write_report=self.write_report,
                retained=self.retained_references)
            if self.source_publication is not None:
                self.source_publication.project_payload(element_obj, element_data)
            processed_image_series: List[Dict[str, Any]] = []
            for index, series_entry_obj in enumerate(
                getattr(element_obj, "image_series", []) or []
            ):
                series_entry_data = image_annotation_entry_to_dict(series_entry_obj)
                if self._is_cv_series_entry(series_entry_obj, series_entry_data):
                    entry_payload = self._write_cv_entry_projection(
                        series_entry_obj,
                        series_entry_data,
                        element_obj,
                        index,
                    )
                    write_report = entry_payload.pop("write_report", None)
                    self._merge_nested_write_report(
                        write_report,
                        owner=(
                            f"gui_elements[{getattr(element_obj, 'id', '')}]"
                            f".image_series[{index}]"
                        ),
                    )
                    processed_image_series.append(
                        self._cv_lightweight_entry_projection(entry_payload)
                    )
                    continue
                entry_payload = self._write_regular_entry_projection(
                    series_entry_obj,
                    series_entry_data,
                    element_obj,
                    index,
                )
                write_report = entry_payload.pop("write_report", None)
                self._merge_nested_write_report(
                    write_report,
                    owner=(
                        f"gui_elements[{getattr(element_obj, 'id', '')}]"
                        f".image_series[{index}]"
                    ),
                )
                processed_image_series.append(entry_payload)
            element_data["image_series"] = processed_image_series
            gui_elements.append(element_data)
        return gui_elements

    @staticmethod
    def _is_cv_series_entry(
        series_entry_obj: ImageAnnotationEntry,
        series_entry_data: Dict[str, Any],
    ) -> bool:
        metadata = series_entry_data.get("cv_metadata")
        if not isinstance(metadata, dict) or not metadata:
            metadata = getattr(series_entry_obj, "cv_metadata", {}) or {}
        if isinstance(metadata, dict) and metadata.get("series_entry_role") == "initial_unprocessed":
            # Initial views carry presentation provenance, but no CV operation.
            # Keep them as image assets instead of inventing recipe-less CV runs.
            return False
        annotation = str(series_entry_data.get("annotation") or "").strip().lower()
        if annotation.startswith("cv_mask") or annotation.startswith("cv_result"):
            return True
        if str(series_entry_data.get("cv_run_id") or "").strip():
            return True
        if str(series_entry_data.get("output_kind") or "").strip():
            return True
        return isinstance(metadata, dict) and bool(metadata)

    @staticmethod
    def _cv_lightweight_entry_projection(
        series_entry_data: Dict[str, Any],
    ) -> Dict[str, Any]:
        keys = (
            "annotation",
            "region_id",
            "timestamp",
            "cv_run_id",
            "output_kind",
            "annotation_target_id",
            "annotation_state",
            "annotation_origin",
            "annotation_needs_review",
            "annotation_request_action",
            "annotation_request_target_kind",
        )
        payload: Dict[str, Any] = {}
        for key in keys:
            if key not in series_entry_data:
                continue
            value = series_entry_data.get(key)
            if key == "annotation_needs_review":
                payload[key] = bool(value)
            elif value not in (None, "", {}, []):
                payload[key] = value
        return payload

    def _write_regular_entry_projection(
        self,
        series_entry_obj: ImageAnnotationEntry,
        series_entry_data: Dict[str, Any],
        element_obj: ScreenElement,
        entry_index: int,
    ) -> Dict[str, Any]:
        return ImageSeriesArtifactWriter(
            artifact_dir_name=self.artifact_dir_name,
            artifact_store=self.artifact_store,
            regions_dict=self.regions,
        ).write_regular_entry(
            series_entry_obj,
            series_entry_data,
            element_obj,
            entry_index,
        )

    @cached_property
    def _source_cv_manifest(self) -> ManifestIndex | None:
        """The manifest of the project being saved over; read only for runs the loader could not read."""
        if not self.source_project_dir or not self.source_artifact_root_rel:
            return None
        try:
            return load_result_manifest(
                self.source_project_dir, f"{self.source_artifact_root_rel}/manifests/result_manifest.json",
            )
        except (OSError, ValueError) as exc:
            self.write_report.warn("source_cv_manifest_unreadable", error=str(exc))
            return None

    def _write_cv_entry_projection(
        self,
        series_entry_obj: ImageAnnotationEntry,
        series_entry_data: Dict[str, Any],
        element_obj: ScreenElement,
        entry_index: int,
    ) -> Dict[str, Any]:
        return CvArtifactImporter(
            CvArtifactImportContext(
                artifact_dir_name=self.artifact_dir_name,
                artifact_store=self.artifact_store,
                manifest=self.manifest,
                selection_ids=self.selection_ids,
                run_ids=self.run_ids,
                regions_dict=self.regions,
                source_project_dir=self.source_project_dir,
                source_artifact_root_rel=self.source_artifact_root_rel,
                source_manifest=lambda: self._source_cv_manifest,
            )
        ).import_entry(
            series_entry_obj,
            series_entry_data,
            element_obj,
            entry_index,
        )

    def _build_image_features(self) -> List[Dict[str, Any]]:
        image_features: List[Dict[str, Any]] = []
        features_map = getattr(self.canvas_controller, "features_map", None)
        if not isinstance(features_map, dict):
            return image_features

        feature_objects = [
            feature_obj
            for feature_obj in features_map.values()
            if isinstance(feature_obj, ImagePrimitiveFeature)
        ]
        self._ensure_feature_display_ids(feature_objects)

        for feature_obj in feature_objects:
            if self.check_current is not None:
                self.check_current()
            feature_data = image_primitive_feature_to_dict(feature_obj)
            if self.source_publication is not None:
                self.source_publication.project_payload(feature_obj, feature_data)
            feature_report: Dict[str, Any] = {}
            if (self.source_publication is not None
                    and not self.source_publication.matches_subject(feature_obj)):
                # The displayed pixels cannot prove a crop from another frame.
                assets_written = False
                feature_report = {"warnings": [{
                    "message": "feature_asset_source_mismatch",
                    "feature_id": str(feature_obj.id),
                }]}
            else:
                # Serialization must not mutate the live feature or its Undo
                # snapshots before the package is successfully published.
                assets_written = write_feature_artifact_projection(
                    canvas_controller=self.canvas_controller,
                    feature_obj=deepcopy(feature_obj),
                    feature_data=feature_data,
                    artifact_dir_name=self.artifact_dir_name,
                    artifact_store=self.artifact_store,
                    source_image_hash=self.source_image_hash,
                    report_out=feature_report,
                )
            if not assets_written:
                preserve_feature_artifacts(
                    feature_data,
                    source_project_dir=self.source_project_dir,
                    source_artifact_root_rel=self.source_artifact_root_rel,
                    artifact_dir_name=self.artifact_dir_name,
                    artifact_store=self.artifact_store,
                    write_report=self.write_report,
                )
            self._merge_nested_write_report(
                feature_report,
                owner=f"image_features[{getattr(feature_obj, 'id', '')}]",
            )
            if assets_written and not feature_report.get("artifacts_written"):
                self._add_feature_asset_report_entries(feature_data)
            elif (
                not assets_written
                and self._feature_assets_expected(feature_obj)
                and not feature_report.get("warnings")
                and not feature_report.get("errors")
            ):
                self.write_report.warn(
                    "feature_assets_not_written",
                    feature_id=str(getattr(feature_obj, "id", "") or ""),
                    kind=self._feature_kind_value(feature_obj),
                )
            self._attach_feature_source(feature_data)
            image_features.append(feature_data)
        return image_features

    def _ensure_feature_display_ids(
        self,
        feature_objects: List[ImagePrimitiveFeature],
    ) -> None:
        allocator = getattr(
            getattr(self.canvas_controller, "graph_manager", None),
            "allocate_subject_numeric_id",
            None,
        )
        missing_features = [
            feature
            for feature in feature_objects
            if not str(getattr(feature, "display_id", "") or "").strip()
        ]
        if not missing_features:
            return
        if not callable(allocator):
            logger.error(
                "ProjectDomainPayloadBuilder: shared subject numeric id "
                "allocator is unavailable for feature save."
            )
            for feature in missing_features:
                self.write_report.error(
                    "feature_display_id_allocator_missing",
                    feature_id=str(getattr(feature, "id", "") or ""),
                )
            return
        occupied_display_ids = {
            str(getattr(feature, "display_id", "") or "").strip()
            for feature in feature_objects
            if str(getattr(feature, "display_id", "") or "").strip().isdigit()
        }
        for feature in missing_features:
            display_id = str(allocator(occupied_display_ids) or "").strip()
            if not display_id.isdigit():
                logger.error(
                    "ProjectDomainPayloadBuilder: allocator returned invalid "
                    "feature display id=%r for feature=%s.",
                    display_id,
                    getattr(feature, "id", ""),
                )
                self.write_report.error(
                    "feature_display_id_invalid",
                    feature_id=str(getattr(feature, "id", "") or ""),
                    display_id=display_id,
                )
                continue
            feature.display_id = display_id
            occupied_display_ids.add(display_id)
            logger.warning(
                "ProjectDomainPayloadBuilder: assigned missing feature display "
                "id %s to %s before save.",
                display_id,
                getattr(feature, "id", ""),
            )
            self.write_report.warn(
                "feature_display_id_assigned_before_save",
                feature_id=str(getattr(feature, "id", "") or ""),
                display_id=display_id,
            )

    def _attach_feature_source(self, feature_data: Dict[str, Any]) -> None:
        if feature_data.get("source"):
            source = feature_data["source"]
            source_id = source.get("source_image_id")
            if source_id:
                matches = [row for row in self.source_images if row.get("id") == source_id]
                if len(matches) != 1 or source.get("source_image_sha256") != matches[0].get("sha256"):
                    raise ValueError(f"Feature source image declaration changed: {source_id}")
                # Save As relocates the complete source package; the feature
                # keeps its own exact material, not the current cover image.
                source["source_image_ref"] = matches[0]["path"]
            return
        if (
            not self.source_image_hash
            and not self.capture_context.get("source_screenshot_id")
            and not self.source_images
        ):
            return
        source_image = self._source_image_for(
            feature_id=str(feature_data.get("id") or "")
        )
        original_hash = dict(feature_data.get("properties") or {}).get(
            "geometry_source_sha256"
        )
        if original_hash and original_hash != source_image.get("sha256"):
            return
        feature_data["source"] = {
            "source_image_id": str(
                source_image.get("id")
                or self.capture_context.get("primary_source_image_id")
                or ""
            ),
            "screenshot_id": str(self.capture_context.get("source_screenshot_id") or ""),
            "source_image_sha256": str(
                source_image.get("sha256")
                or source_image.get("source_image_sha256")
                or self.source_image_hash
                or ""
            ),
            "source_image_ref": str(
                source_image.get("path")
                or source_image.get("source_image_ref")
                or self.base_screenshot_rel_path
                or ""
            ),
        }

    def _build_feature_matches(self) -> List[Dict[str, Any]]:
        feature_matches: List[Dict[str, Any]] = []
        feature_matches_map = getattr(self.canvas_controller, "feature_matches_map", None)
        if not isinstance(feature_matches_map, dict):
            return feature_matches
        for match_obj in feature_matches_map.values():
            if isinstance(match_obj, FeatureMatch):
                source_image_entry = self._source_image_for(
                    feature_id=str(match_obj.feature_id or ""),
                    match_id=str(match_obj.id or ""),
                )
                coordinate_contract = self._feature_match_coordinate_contract(
                    source_image_entry,
                )
                source_image = self._feature_match_source_image(
                    coordinate_contract,
                    source_image_entry,
                )
                feature_matches.append(
                    feature_match_to_dict(
                        match_obj,
                        coordinate_contract=coordinate_contract,
                        source_image=source_image,
                    )
                )
        return feature_matches

    def _source_image_for(
        self,
        *,
        feature_id: str = "",
        match_id: str = "",
    ) -> Dict[str, Any]:
        feature_key = str(feature_id or "").strip()
        match_key = str(match_id or "").strip()

        def _entry_matches(source: Dict[str, Any]) -> bool:
            used_by = source.get("used_by") if isinstance(source, dict) else {}
            if not isinstance(used_by, dict):
                return False
            feature_ids = {
                str(item) for item in list(used_by.get("image_feature_ids") or [])
            }
            match_ids = {
                str(item) for item in list(used_by.get("feature_match_ids") or [])
            }
            return bool(
                (feature_key and feature_key in feature_ids)
                or (match_key and match_key in match_ids)
            )

        for raw_source in self.source_images:
            source = dict(raw_source or {}) if isinstance(raw_source, dict) else {}
            if source.get("is_primary") is True:
                continue
            if _entry_matches(source):
                return source
        for raw_source in self.source_images:
            source = dict(raw_source or {}) if isinstance(raw_source, dict) else {}
            if _entry_matches(source):
                return source
        return dict(self.source_images[0]) if self.source_images else {}

    def _feature_match_coordinate_contract(
        self,
        source_image: Dict[str, Any] | None = None,
    ) -> Dict[str, Any]:
        source_payload = dict(source_image or {}) if isinstance(source_image, dict) else {}
        contract = dict(source_payload.get("coordinate_contract") or {})
        if not contract:
            contract = CanvasImageContext.from_capture_context(
                self.capture_context
            ).coordinate_contract()
        if source_payload.get("sha256"):
            contract["source_image_sha256"] = str(source_payload.get("sha256") or "")
        elif self.source_image_hash:
            contract["source_image_sha256"] = self.source_image_hash
        if source_payload.get("path"):
            contract["source_image_ref"] = str(source_payload.get("path") or "")
        if source_payload.get("size_px"):
            contract["raw_size_px"] = dict(source_payload.get("size_px") or {})
        return contract

    def _feature_match_source_image(
        self,
        coordinate_contract: Dict[str, Any],
        source_image: Dict[str, Any] | None = None,
    ) -> Dict[str, Any]:
        source_payload = (
            dict(source_image or {}) if isinstance(source_image, dict) else {}
        )
        payload = {
            "source_image_id": str(
                source_payload.get("id")
                or self.capture_context.get("primary_source_image_id")
                or ""
            ),
            "screenshot_id": str(
                source_payload.get("source_screenshot_id")
                or self.capture_context.get("source_screenshot_id")
                or ""
            ),
            "source_image_ref": str(
                source_payload.get("path")
                or self.base_screenshot_rel_path
                or coordinate_contract.get("source_image_ref")
                or ""
            ),
            "source_image_sha256": str(
                source_payload.get("sha256")
                or self.source_image_hash
                or coordinate_contract.get("source_image_sha256")
                or ""
            ),
        }
        return {
            key: value
            for key, value in payload.items()
            if value not in (None, "", {}, [])
        }

    def _build_edges(self) -> List[Dict[str, Any]]:
        edges: List[Dict[str, Any]] = []
        graph_manager = getattr(self.canvas_controller, "graph_manager", None)
        if graph_manager is None:
            return edges
        if hasattr(graph_manager, "get_all_edges"):
            try:
                edge_values = graph_manager.get_all_edges().values()
            except Exception as exc:
                self.write_report.warn(
                    "graph_edges_read_failed",
                    error=str(exc),
                )
                edge_values = []
        elif isinstance(getattr(graph_manager, "edge_objects", None), dict):
            edge_values = graph_manager.edge_objects.values()
        else:
            self.write_report.warn("graph_edges_source_missing")
            edge_values = []
        for edge_obj in edge_values:
            if isinstance(edge_obj, Edge):
                edges.append(edge_to_dict(edge_obj))
        return edges

    def _merge_nested_write_report(
        self,
        report_payload: Any,
        *,
        owner: str = "",
    ) -> None:
        if not isinstance(report_payload, dict):
            return
        for artifact in list(report_payload.get("artifacts_written") or []):
            if not isinstance(artifact, dict):
                continue
            self.write_report.add_artifact(
                str(artifact.get("kind") or "artifact"),
                artifact_ref=str(
                    artifact.get("artifact_ref") or artifact.get("ref") or ""
                ),
                path=str(artifact.get("path") or ""),
                role=str(artifact.get("role") or ""),
            )
        for warning in list(report_payload.get("warnings") or []):
            if isinstance(warning, dict):
                payload = dict(warning)
                message = str(payload.pop("message", "") or "warning")
                payload.setdefault("owner", owner)
                self.write_report.warn(message, **payload)
        for error in list(report_payload.get("errors") or []):
            if isinstance(error, dict):
                payload = dict(error)
                message = str(payload.pop("message", "") or "error")
                payload.setdefault("owner", owner)
                self.write_report.error(message, **payload)

    def _add_feature_asset_report_entries(self, feature_data: Dict[str, Any]) -> None:
        feature_id = str(feature_data.get("id") or "")
        for asset in list(feature_data.get("assets") or []):
            if not isinstance(asset, dict):
                continue
            self.write_report.add_artifact(
                str(asset.get("kind") or asset.get("role") or "feature_asset"),
                artifact_ref=str(asset.get("artifact_ref") or asset.get("ref") or ""),
                path=str(asset.get("path") or ""),
                role=str(asset.get("role") or ""),
            )
            if not (asset.get("artifact_ref") or asset.get("ref")):
                self.write_report.warn(
                    "feature_asset_ref_missing",
                    feature_id=feature_id,
                    role=str(asset.get("role") or ""),
                )

    @staticmethod
    def _feature_kind_value(feature_obj: ImagePrimitiveFeature) -> str:
        kind = getattr(feature_obj, "kind", "")
        return kind.value if hasattr(kind, "value") else str(kind or "")

    def _feature_assets_expected(self, feature_obj: ImagePrimitiveFeature) -> bool:
        return bool(
            getattr(feature_obj, "geometry", None) is not None
            and self._feature_kind_value(feature_obj)
            in FeatureArtifactWriter._CROPPABLE_KINDS
        )
