"""Materialize an entire canonical project before touching its live owner."""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
import uuid

import numpy as np

from camera_calibration.application.library import CalibrationLibrary
from mode_plugins.project_target import validate_target_state
from screen_selector.cv.delivery_contracts import project_cv_delivery_profile
from screen_selector.cv.image_artifacts.reader import ImageArtifactReader, to_rgba
from screen_selector.cv.timeline.selection.persistence import snapshot_from_mapping
from screen_selector.selector.application.selection_area_service import SelectionAreaService
from screen_selector.selector.application.temporal_markup_service import read_temporal_markup_project_payload
from screen_selector.selector.domain.canvas_layers import CanvasLayerStack
from screen_selector.selector.domain.canvas_object_state import CanvasObjectProjectState
from screen_selector.selector.domain.graph import GraphManager
from screen_selector.selector.domain.selection_subject import SelectionSubjectKind
from .cv_variant_artifacts import load_cv_variant_project_artifact
from .feature_issue_projection import feature_issue_projection_from_payload
from .named_graph_artifacts import load_named_graph_project_artifact
from .project_canvas_image_loader import ProjectCanvasImageLoader
from .project_domain_payload_loader import ProjectDomainLoadReport, ProjectDomainPayloadLoader
from .project_load_contracts import (
    PreparedProjectDomain, PreparedProjectLoad, PreparedProjectMetadata, PreparedProjectRegion,
    PROJECT_PAYLOAD_SECTION_KEYS,
)
from .project_load_manifest import enrich_entry_from_manifest, merge_manifest_cv_entries
from .project_package_reader import ProjectPackageReader
from .sequence_experiment_artifacts import load_sequence_experiment_project_artifact
from .tree_module_registry import validate_tree_module_registry


class ProjectLoadPreparationError(ValueError):
    def __init__(self, report):
        self.report = report
        super().__init__("project_load_preparation_failed")


@dataclass
class _ProjectDomainDraft:
    """Finite mutable loader ports, with no UI, native owner or live callbacks."""
    graph_manager: GraphManager = field(default_factory=GraphManager)
    features_map: dict = field(default_factory=dict)
    feature_matches_map: dict = field(default_factory=dict)
    markup_groups_map: dict = field(default_factory=dict)

    @property
    def elements_map(self):
        return self.graph_manager.elements


def _library_state(*, payload=None, artifact_ref="", content_hash="", error=""):
    return {"payload": copy.deepcopy(payload or {}), "artifact_ref": artifact_ref,
            "content_hash": content_hash, "error": error}


def _prepare_regions(read, draft, report):
    reader = ImageArtifactReader()
    root = Path(read.project_dir).resolve(strict=True)
    regions = []
    for element in draft.graph_manager.elements.values():
        for entry in element.image_series:
            region_id = entry.region_id
            if not region_id:
                continue
            if not isinstance(region_id, str) or region_id != region_id.strip():
                raise ValueError("project_region_id_invalid")
            info = read.regions.get(region_id, {})
            kind = info.get("kind", "element_view")
            if not isinstance(kind, str) or not kind:
                raise ValueError("project_region_kind_invalid")
            image_path = entry.image_path or info.get("image_path", "")
            path = root / image_path  # An absolute image path replaces the root.
            if kind == "cv_result" and entry.cv_run_id and (not image_path or not path.exists()):
                # A CV result is derived: Save writes one without a picture, and the project opens without it.
                report.warn("cv_result_region_image_missing", element_id=str(element.id), region_id=region_id,
                            cv_run_id=entry.cv_run_id, image_path=image_path)
                continue
            if not image_path:
                raise ValueError("project_region_image_missing")
            path = path.resolve(strict=True)
            if not path.is_relative_to(root):
                raise ValueError("project_region_image_outside_project")
            rgba = to_rgba(reader.read(path, verify=True))
            if rgba.dtype != np.uint8 or rgba.ndim != 3 or rgba.shape[2] != 4 or not rgba.size:
                raise ValueError("project_region_pixels_invalid")
            rgba = rgba.copy()
            rgba.flags.writeable = False
            regions.append(PreparedProjectRegion(region_id, str(path), kind, rgba))
            report.loaded("region_material", region_id=region_id, path=str(path))
    return tuple(regions)


def prepare_project_load(filepath: str, *, attempt_id: str, expected_entry_sha256=None) -> PreparedProjectLoad:
    report = ProjectDomainLoadReport.create()
    try:
        options = ({"expected_entry_sha256": expected_entry_sha256}
                   if expected_entry_sha256 is not None else {})
        read = ProjectPackageReader().read(filepath, **options)
        if not read.ok:
            report.error("project_package_read_failed", path=filepath,
                         error=read.error, error_detail=read.error_detail)
            raise ProjectLoadPreparationError(report.to_dict())
        data = read.payload
        if data.get("project_import"):
            from .project_merge.preservation import read_project_import_receipt

            read_project_import_receipt(data["project_import"], source_project_dir=read.project_dir,
                                        source_artifact_root=read.artifact_root_rel)
        read_temporal_markup_project_payload(data, read.canonical_project_path)
        image = ProjectCanvasImageLoader.prepare_base_image(read)
        draft = _ProjectDomainDraft()
        elements_data, uuid_to_numeric_id, numeric_id_to_uuid, json_id_to_uuid = {}, {}, {}, {}
        manifest_args = dict(project_dir=read.project_dir, artifact_root_rel=read.artifact_root_rel,
                             manifest_index=read.manifest_index)
        elements_loaded = ProjectDomainPayloadLoader.load_gui_elements(
            raw_elements=data.get("gui_elements", []), graph_manager=draft.graph_manager,
            elements_data=elements_data, uuid_to_numeric_id=uuid_to_numeric_id,
            numeric_id_to_uuid=numeric_id_to_uuid, json_id_to_uuid_map=json_id_to_uuid,
            resolve_series_image_path=partial(ProjectCanvasImageLoader.resolve_series_image_path, read.project_dir),
            enrich_entry_from_manifest=lambda entry: enrich_entry_from_manifest(entry=entry, **manifest_args),
            merge_manifest_entries=lambda element: merge_manifest_cv_entries(element_obj=element, **manifest_args),
            load_report=report,
        )
        features_data, feature_matches_data = {}, {}
        domain_result = ProjectDomainPayloadLoader(
            canvas_controller=draft, features_data=features_data,
            feature_matches_data=feature_matches_data, load_report=report,
        ).load(data)
        edges_loaded = ProjectDomainPayloadLoader.load_graph_edges(
            graph_manager=draft.graph_manager, raw_edges=data.get("edges", []),
            get_numeric_id_by_uuid=uuid_to_numeric_id.get, features_map=draft.features_map,
            load_report=report,
        )
        if elements_loaded:
            edges_loaded = ProjectDomainPayloadLoader.load_hierarchy_edges(
                graph_manager=draft.graph_manager, elements_data=elements_data,
                json_id_to_uuid_map=json_id_to_uuid,
                get_numeric_id_by_uuid=uuid_to_numeric_id.get, load_report=report,
            ) or edges_loaded
        object_state = CanvasObjectProjectState.from_payload(data["canvas_object_state"], valid_ids={
            SelectionSubjectKind.ELEMENT: set(draft.elements_map),
            SelectionSubjectKind.FEATURE: set(draft.features_map),
            SelectionSubjectKind.EDGE: set(draft.graph_manager.edge_objects),
        })
        layers = CanvasLayerStack.from_project_payload(data["canvas_layer_state"])
        calibration = (CalibrationLibrary.from_dict(data["camera_calibration_library"]).to_dict()
                       if "camera_calibration_library" in data else None)
        modules, diagnostics = validate_tree_module_registry(
            project_dir=read.project_dir,
            project_payload={**data, "_project_json_path": read.canonical_project_path},
            entries=data.get("tree_modules", []),
        )
        if "tree_modules" in data:
            data["tree_modules"] = modules
        for diagnostic in diagnostics:
            report.warn("tree_module_diagnostic", **diagnostic)
        feature_report = feature_issue_projection_from_payload(data)
        report.add_report("feature_validation_report", feature_report)
        for issue in feature_report.get("feature_issues", []):
            payload = {key: value for key, value in issue.items() if key != "severity"}
            if issue.get("severity") == "error":
                report.error("feature_validation_issue", **payload)
            else:
                report.warn("feature_validation_issue", **payload)
        membership = SelectionAreaService(graph_manager=draft.graph_manager,
                                          elements_map=draft.elements_map, features_map=draft.features_map)
        for issue in membership.validate_loaded_membership():
            report.warn("selection_area_membership_inconsistent", **issue)
        regions = _prepare_regions(read, draft, report)
        timeline = snapshot_from_mapping(read.timeline_selection) if read.timeline_selection else None
        project_id = str(uuid.UUID(str(data["project_info"]["project_id"])))
        libraries = {}
        for name, loader in (("sequence_experiment", load_sequence_experiment_project_artifact),
                             ("named_graph", load_named_graph_project_artifact)):
            loaded = loader(project_payload=data, project_dir=read.project_dir,
                            artifact_root_rel=read.artifact_root_rel)
            libraries[name] = _library_state(
                payload=loaded.library.to_dict() if loaded.library is not None else None,
                artifact_ref=loaded.artifact_ref, content_hash=loaded.content_hash, error=loaded.error,
            )
            if loaded.error:
                code = ("sequence_experiment_library_unavailable" if name == "sequence_experiment"
                        else "named_graph_artifact_library_unavailable")
                report.warn(code, error=loaded.error, artifact_ref=loaded.artifact_ref)
        variant = load_cv_variant_project_artifact(project_payload=data, project_dir=read.project_dir,
                                                   artifact_root_rel=read.artifact_root_rel)
        if variant.error:
            report.warn("cv_variant_library_unavailable", error=variant.error)
        metadata = PreparedProjectMetadata(
            current_project_id=project_id, current_project_dir=read.project_dir,
            current_artifact_root_rel=read.artifact_root_rel,
            current_cv_result_manifest_path=read.manifest_rel_path,
            current_manifest_index=read.manifest_index,
            current_project_payload_snapshot={key: data[key] for key in PROJECT_PAYLOAD_SECTION_KEYS if key in data},
            current_save_diagnostics=read.metadata, current_save_profile_payload=read.save_profile,
            current_platform_target=validate_target_state(data.get("platform_target")),
            current_cv_delivery_profile=project_cv_delivery_profile(data).to_dict(),
            current_capture_context=image.capture_context,
            current_sequence_experiment_library_state=libraries["sequence_experiment"],
            current_named_graph_artifact_library_state=libraries["named_graph"],
            current_cv_variant_library_state=_library_state(payload=variant.payload, artifact_ref=variant.artifact_ref,
                                                           content_hash=variant.content_hash, error=variant.error),
        )
        if report.errors:
            raise ProjectLoadPreparationError(report.to_dict())
        return PreparedProjectLoad(
            attempt_id, read,
            PreparedProjectDomain(
                draft.graph_manager, draft.features_map, draft.feature_matches_map, draft.markup_groups_map,
                elements_data, uuid_to_numeric_id, numeric_id_to_uuid, object_state, layers, modules,
                copy.deepcopy(data.get("feature_operation_history", [])), calibration,
            ),
            metadata, image.source, image.image_context, regions, timeline, report.to_dict(),
            bool(elements_loaded or domain_result.features_present or domain_result.feature_matches_present
                 or domain_result.markup_groups_present), bool(edges_loaded),
        )
    except ProjectLoadPreparationError:
        raise
    except Exception as exc:
        report.error("project_load_materialization_failed", path=filepath, error=str(exc))
        raise ProjectLoadPreparationError(report.to_dict()) from exc
