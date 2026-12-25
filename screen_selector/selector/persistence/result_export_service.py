from __future__ import annotations

import copy
import datetime
import hashlib
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List

from screen_selector.selector.persistence.project_cv_store import resolve_project_path
from screen_selector.selector.application.feature_operation_history import (
    compact_feature_operation_history,
)
from screen_selector.selector.persistence.mode_package_refs import (
    collect_mode_package_refs_from_elements,
)
from screen_selector.selector.persistence.project_package_reader import (
    ProjectPackageReadResult,
    ProjectPackageReader,
)
from screen_selector.selector.persistence.feature_issue_projection import (
    feature_issue_projection_from_payload,
)
from screen_selector.selector.persistence.serializers import (
    PROJECT_FOR_AI_AGENT_SCHEMA_URI,
    PROJECT_FOR_AI_AGENT_SCHEMA_VERSION,
    PROJECT_JSON_ROLE_CANONICAL,
    PROJECT_JSON_ROLE_FOR_AI_AGENT,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ResultExportWriteResult:
    ok: bool
    path: str = ""
    error: str = ""


class ResultExportService:
    """Builds agent-facing result JSON from the canonical project package."""

    DEFAULT_SUFFIX = ".for_ai_agent.json"

    def build_from_project_file(
        self,
        project_json_path: str,
        *,
        export_profile: Dict[str, Any] | None = None,
    ) -> Dict[str, Any]:
        read_result = ProjectPackageReader().read(project_json_path)
        if not read_result.ok:
            raise ValueError(read_result.error or "project_read_failed")
        return self.build_from_read_result(
            read_result,
            project_json_path=project_json_path,
            export_profile=export_profile,
        )

    def build_from_read_result(
        self,
        read_result: ProjectPackageReadResult,
        *,
        project_json_path: str = "",
        export_profile: Dict[str, Any] | None = None,
    ) -> Dict[str, Any]:
        payload = _deepcopy_dict(read_result.payload)
        project_path = Path(str(project_json_path or "")).resolve()
        manifest_payload = self._load_manifest_payload(
            project_dir=read_result.project_dir,
            manifest_rel_path=read_result.manifest_rel_path,
        )
        feature_ids_by_owner = self._feature_ids_by_owner(
            payload.get("image_features"),
        )
        series_cv_run_ids_by_owner = self._series_cv_run_ids_by_owner(
            payload.get("gui_elements"),
        )
        cv_output_assets_by_run_kind = self._cv_output_assets_by_run_kind(
            manifest_payload,
        )
        feature_issue_projection = feature_issue_projection_from_payload(payload)

        source_project = {
            "ref": project_path.name if str(project_path) else "",
            "sha256": self._sha256_file(project_path),
            "json_role": str(payload.get("json_role") or PROJECT_JSON_ROLE_CANONICAL),
            "schema_version": str(payload.get("schema_version") or ""),
        }
        source_project = _drop_empty(source_project)

        profile = {
            "name": "unified_agent_context",
            "schema_version": PROJECT_FOR_AI_AGENT_SCHEMA_VERSION,
            "source": "canonical_project",
            "feature_projection": "canonical_agent",
            "relation_model": "edges",
            "automation_profiles": "extension_defined",
        }
        profile.update(_deepcopy_dict(export_profile))

        result: Dict[str, Any] = {
            "$schema": PROJECT_FOR_AI_AGENT_SCHEMA_URI,
            "json_role": PROJECT_JSON_ROLE_FOR_AI_AGENT,
            "schema_version": PROJECT_FOR_AI_AGENT_SCHEMA_VERSION,
            "producer": "Screph",
            "created_at": datetime.datetime.now(
                datetime.timezone.utc
            ).isoformat(),
            "source_project": source_project,
            "project_documents": _drop_empty(
                {
                    "canonical_project_ref": project_path.name
                    if str(project_path)
                    else "",
                    "artifact_root": read_result.artifact_root_rel,
                    "cv_result_manifest_path": read_result.manifest_rel_path,
                }
            ),
            "export_profile": profile,
            "project_info": _deepcopy_dict(payload.get("project_info")),
            "coordinate_contract": _deepcopy_dict(
                payload.get("coordinate_contract")
            ),
            "context": _deepcopy_dict(payload.get("context")),
            "capture_context": _deepcopy_dict(payload.get("capture_context")),
            "source_images": _deepcopy_list(payload.get("source_images")),
            "elements": self._build_elements(
                payload.get("gui_elements"),
                feature_ids_by_owner=feature_ids_by_owner,
                cv_run_ids_by_owner=series_cv_run_ids_by_owner,
                cv_output_assets_by_run_kind=cv_output_assets_by_run_kind,
            ),
            "relations": self._build_relations(payload.get("edges")),
            "image_features": _deepcopy_list(payload.get("image_features")),
            "feature_issues": _deepcopy_list(
                feature_issue_projection.get("feature_issues")
            ),
            "feature_issue_summary": _deepcopy_dict(
                feature_issue_projection.get("feature_issue_summary")
            ),
            "feature_matches": _deepcopy_list(payload.get("feature_matches")),
            "feature_operation_history": compact_feature_operation_history(
                payload.get("feature_operation_history")
            ),
            "cv": self._build_cv_section(
                manifest_payload=manifest_payload,
                manifest_rel_path=read_result.manifest_rel_path,
            ),
            "assets": self._collect_assets(
                project_payload=payload,
                manifest_payload=manifest_payload,
                project_dir=read_result.project_dir,
                artifact_root_rel=read_result.artifact_root_rel,
            ),
            "tree_modules": self._build_tree_modules(payload.get("tree_modules")),
            "mode_package_refs": collect_mode_package_refs_from_elements(
                _iter_dicts(payload.get("gui_elements"))
            ),
            "authoring_context": _drop_empty(
                {
                    "save_profile": _deepcopy_dict(read_result.save_profile),
                    "feature_output_profile": _deepcopy_dict(
                        read_result.feature_output_profile
                    ),
                    "timeline_selection": _deepcopy_dict(
                        read_result.timeline_selection
                    ),
                }
            ),
        }
        return {
            key: value
            for key, value in result.items()
            if value not in (None, "", {}, [])
        }

    def write_for_ai_agent_project_file(
        self,
        project_json_path: str,
        *,
        output_path: str | None = None,
        export_profile: Dict[str, Any] | None = None,
    ) -> ResultExportWriteResult:
        target = Path(
            output_path
            or self.default_output_path(project_json_path)
        )
        try:
            result = self.build_from_project_file(
                project_json_path,
                export_profile=export_profile,
            )
            target.write_text(
                json.dumps(result, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            return ResultExportWriteResult(ok=True, path=str(target))
        except Exception as exc:
            logger.error("Could not write for_ai_agent result export: %s", exc)
            return ResultExportWriteResult(ok=False, path=str(target), error=str(exc))

    @classmethod
    def default_output_path(cls, project_json_path: str) -> str:
        project_path = Path(str(project_json_path or ""))
        return str(project_path.with_name(f"{project_path.stem}{cls.DEFAULT_SUFFIX}"))

    @staticmethod
    def _sha256_file(path: Path) -> str:
        try:
            return hashlib.sha256(path.read_bytes()).hexdigest()
        except Exception:
            return ""

    @staticmethod
    def _load_manifest_payload(
        *,
        project_dir: str,
        manifest_rel_path: str,
    ) -> Dict[str, Any]:
        if not manifest_rel_path:
            return {}
        path = resolve_project_path(project_dir, manifest_rel_path)
        if path is None or not path.exists():
            return {}
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.error("Could not read CV result manifest for export: %s", exc)
            return {}
        return _deepcopy_dict(payload)

    @staticmethod
    def _feature_ids_by_owner(raw_features: Any) -> Dict[str, List[str]]:
        result: Dict[str, List[str]] = {}
        for feature in _iter_dicts(raw_features):
            owner = str(feature.get("owner_element_id") or "").strip()
            feature_id = str(feature.get("id") or "").strip()
            if owner and feature_id:
                result.setdefault(owner, []).append(feature_id)
        return result

    @staticmethod
    def _series_cv_run_ids_by_owner(raw_elements: Any) -> Dict[str, List[str]]:
        result: Dict[str, List[str]] = {}
        for element in _iter_dicts(raw_elements):
            element_id = str(element.get("id") or "").strip()
            if not element_id:
                continue
            run_ids: List[str] = []
            for entry in _iter_dicts(element.get("image_series")):
                run_id = str(entry.get("cv_run_id") or "").strip()
                if run_id and run_id not in run_ids:
                    run_ids.append(run_id)
            if run_ids:
                result[element_id] = run_ids
        return result

    def _build_elements(
        self,
        raw_elements: Any,
        *,
        feature_ids_by_owner: Dict[str, List[str]],
        cv_run_ids_by_owner: Dict[str, List[str]],
        cv_output_assets_by_run_kind: Dict[str, Dict[str, List[Dict[str, Any]]]],
    ) -> List[Dict[str, Any]]:
        elements: List[Dict[str, Any]] = []
        raw_element_list = list(_iter_dicts(raw_elements))
        element_by_id = {
            str(element.get("id") or "").strip(): element
            for element in raw_element_list
            if str(element.get("id") or "").strip()
        }
        for element in raw_element_list:
            element_id = str(element.get("id") or "").strip()
            item = _copy_present(
                element,
                [
                    "id",
                    "uuid_val",
                    "display_id",
                    "name",
                    "element_type",
                    "bounding_box",
                    "geometry_type",
                    "geometry_data",
                    "type_namespace",
                    "type_catalog_id",
                    "type_id",
                    "description_human",
                    "description_llm_prompt",
                    "ocr_text",
                    "ocr_confidence",
                    "parent_id",
                    "children_ids",
                    "properties",
                ],
            )
            item["image_series"] = [
                self._build_image_series_entry(
                    entry,
                    cv_output_assets_by_run_kind=cv_output_assets_by_run_kind,
                )
                for entry in _iter_dicts(element.get("image_series"))
            ]
            feature_ids = list(feature_ids_by_owner.get(element_id, []))
            if feature_ids:
                item["image_feature_ids"] = feature_ids
            cv_run_ids = list(cv_run_ids_by_owner.get(element_id, []))
            if cv_run_ids:
                item["cv_run_ids"] = cv_run_ids
            if _is_selection_area_payload(element):
                item["source_mode"] = _selection_area_source_mode(element)
                item["selection_area"] = _selection_area_export_summary(
                    element,
                    element_by_id=element_by_id,
                    owned_feature_ids=feature_ids,
                )
            elements.append(_drop_empty(item))
        return elements

    @classmethod
    def _build_image_series_entry(
        cls,
        entry: Dict[str, Any],
        *,
        cv_output_assets_by_run_kind: Dict[str, Dict[str, List[Dict[str, Any]]]],
    ) -> Dict[str, Any]:
        payload = _copy_present(
            entry,
            [
                "image_path",
                "annotation",
                "region_id",
                "timestamp",
                "cv_metadata_path",
                "cv_run_id",
                "output_kind",
                "assets",
                "annotation_target_id",
                "annotation_state",
                "annotation_origin",
                "annotation_needs_review",
                "annotation_request_action",
                "annotation_request_target_kind",
            ],
        )
        output_assets = cls._output_assets_for_image_series_entry(
            payload,
            cv_output_assets_by_run_kind=cv_output_assets_by_run_kind,
        )
        if output_assets:
            payload["output_assets"] = output_assets
            output_refs = [
                str(asset.get("artifact_ref") or asset.get("ref") or "").strip()
                for asset in output_assets
                if str(asset.get("artifact_ref") or asset.get("ref") or "").strip()
            ]
            if output_refs:
                payload["output_asset_refs"] = output_refs
        return payload

    @staticmethod
    def _cv_output_assets_by_run_kind(
        manifest_payload: Dict[str, Any],
    ) -> Dict[str, Dict[str, List[Dict[str, Any]]]]:
        result: Dict[str, Dict[str, List[Dict[str, Any]]]] = {}
        for run in _iter_dicts(manifest_payload.get("cv_runs")):
            run_id = str(run.get("run_id") or "").strip()
            if not run_id:
                continue
            outputs = run.get("outputs") if isinstance(run.get("outputs"), dict) else {}
            run_assets: Dict[str, List[Dict[str, Any]]] = {"__all__": []}
            seen_by_key: Dict[str, set[tuple[str, str, str, str]]] = {
                "__all__": set()
            }

            def append_asset(key: str, asset_payload: Dict[str, Any]) -> None:
                identity = _asset_identity(asset_payload)
                seen = seen_by_key.setdefault(key, set())
                if identity in seen:
                    return
                seen.add(identity)
                run_assets.setdefault(key, []).append(asset_payload)

            for asset in _iter_dicts(outputs.get("assets")):
                asset_payload = _deepcopy_dict(asset)
                if not asset_payload:
                    continue
                append_asset("__all__", asset_payload)
                for key in (
                    str(asset_payload.get("kind") or "").strip().lower(),
                    str(asset_payload.get("role") or "").strip().lower(),
                ):
                    if key:
                        append_asset(key, asset_payload)
            result[run_id] = run_assets
        return result

    @staticmethod
    def _output_assets_for_image_series_entry(
        entry: Dict[str, Any],
        *,
        cv_output_assets_by_run_kind: Dict[str, Dict[str, List[Dict[str, Any]]]],
    ) -> List[Dict[str, Any]]:
        run_id = str(entry.get("cv_run_id") or "").strip()
        if not run_id:
            return []
        run_assets = cv_output_assets_by_run_kind.get(run_id)
        if not run_assets:
            return []
        output_kind = str(entry.get("output_kind") or "").strip().lower()
        assets = (
            run_assets.get(output_kind)
            if output_kind
            else run_assets.get("__all__")
        )
        return _deepcopy_list(assets or [])

    @staticmethod
    def _build_relations(raw_edges: Any) -> List[Dict[str, Any]]:
        relations: List[Dict[str, Any]] = []
        for edge in _iter_dicts(raw_edges):
            source = edge.get("source")
            target = edge.get("target")
            if not isinstance(source, dict) or not isinstance(target, dict):
                raise ValueError(
                    f"Relation {edge.get('id', '')!r} has invalid typed endpoints."
                )
            relation = {
                "id": str(edge.get("id") or ""),
                "source": {
                    "kind": str(source.get("kind") or ""),
                    "id": str(source.get("id") or ""),
                },
                "target": {
                    "kind": str(target.get("kind") or ""),
                    "id": str(target.get("id") or ""),
                },
                "relation_type": str(edge.get("edge_type") or ""),
                "description": str(edge.get("description") or ""),
                "properties": _deepcopy_dict(edge.get("properties")),
            }
            if relation["relation_type"] == "hierarchy":
                if (
                    relation["source"]["kind"] != "element"
                    or relation["target"]["kind"] != "element"
                ):
                    raise ValueError("Hierarchy relation requires element endpoints.")
                relation["derived_index"] = {
                    "parent_id": relation["source"]["id"],
                    "child_id": relation["target"]["id"],
                }
            relations.append(_drop_empty(relation))
        return relations

    @staticmethod
    def _build_cv_section(
        *,
        manifest_payload: Dict[str, Any],
        manifest_rel_path: str,
    ) -> Dict[str, Any]:
        if not manifest_payload:
            return {}
        return _drop_empty(
            {
                "manifest_path": manifest_rel_path,
                "manifest_json_role": manifest_payload.get("json_role"),
                "schema_version": manifest_payload.get("schema_version"),
                "schema_version_semver": manifest_payload.get(
                    "schema_version_semver"
                ),
                "selections": _deepcopy_list(manifest_payload.get("selections")),
                "runs": _deepcopy_list(manifest_payload.get("cv_runs")),
                "metadata": _deepcopy_dict(manifest_payload.get("metadata")),
            }
        )

    @staticmethod
    def _build_tree_modules(raw_modules: Any) -> List[Dict[str, Any]]:
        modules: List[Dict[str, Any]] = []
        for entry in _iter_dicts(raw_modules):
            module = _drop_empty(
                _copy_present(
                    entry,
                    [
                        "module_id",
                        "module_slug",
                        "name",
                        "description",
                        "class_name",
                        "root_element_id",
                        "module_json_ref",
                        "class_file_ref",
                        "agent_task_ref",
                        "asset_mode",
                        "freshness",
                        "source_tree_hash",
                        "updated_at",
                    ],
                )
            )
            if module:
                modules.append(module)
        return modules

    def _collect_assets(
        self,
        *,
        project_payload: Dict[str, Any],
        manifest_payload: Dict[str, Any],
        project_dir: str = "",
        artifact_root_rel: str = "",
    ) -> List[Dict[str, Any]]:
        assets: List[Dict[str, Any]] = []
        seen: set[tuple[str, str, str]] = set()

        def add(owner: str, raw: Dict[str, Any], *, kind: str = "") -> None:
            item = self._asset_payload(owner, raw, kind=kind)
            if not item:
                return
            key = (
                str(item.get("owner") or ""),
                str(item.get("artifact_ref") or item.get("ref") or ""),
                str(item.get("path") or ""),
            )
            if key in seen:
                return
            seen.add(key)
            assets.append(item)

        for index, source in enumerate(_iter_dicts(project_payload.get("source_images"))):
            add(f"source_images[{index}]", source, kind="source_image")

        for feature in _iter_dicts(project_payload.get("image_features")):
            owner = f"image_features[{feature.get('id') or ''}]"
            for asset in _iter_dicts(feature.get("assets")):
                add(owner, asset, kind=str(asset.get("kind") or "feature_asset"))

        for element in _iter_dicts(project_payload.get("gui_elements")):
            element_id = str(element.get("id") or "")
            for index, entry in enumerate(_iter_dicts(element.get("image_series"))):
                owner = f"elements[{element_id}].image_series[{index}]"
                for asset in _iter_dicts(entry.get("assets")):
                    add(owner, asset, kind=str(asset.get("kind") or "image_series"))

        regions = project_payload.get("regions")
        if isinstance(regions, dict):
            for region_id, region in regions.items():
                if not isinstance(region, dict):
                    continue
                owner = f"regions[{region_id}]"
                for asset in _iter_dicts(region.get("assets")):
                    add(owner, asset, kind=str(asset.get("kind") or "region"))
                if region.get("artifact_ref") or region.get("ref"):
                    add(owner, region, kind=str(region.get("kind") or "region"))

        for run in _iter_dicts(manifest_payload.get("cv_runs")):
            run_owner = f"cv.runs[{run.get('run_id') or ''}]"
            for key, kind in (
                ("config_snapshot_ref", "cv_config_snapshot"),
                ("execution_recipe_ref", "cv_execution_recipe"),
                ("metrics_ref", "cv_metrics"),
            ):
                ref = str(run.get(key) or "").strip()
                if ref:
                    add(run_owner, {"artifact_ref": ref}, kind=kind)
            outputs = run.get("outputs")
            if not isinstance(outputs, dict):
                continue
            for asset in _iter_dicts(outputs.get("assets")):
                add(run_owner, asset, kind=str(asset.get("kind") or "cv_output"))
            recipe_ref = str(run.get("execution_recipe_ref") or "").strip()
            if recipe_ref and project_dir and artifact_root_rel:
                recipe_path = resolve_project_path(
                    project_dir,
                    f"{artifact_root_rel}/{recipe_ref}",
                )
                if recipe_path is not None and recipe_path.exists():
                    try:
                        from screen_selector.cv.result_store.execution_recipe import (
                            CVExecutionRecipeGraph,
                        )

                        recipe = CVExecutionRecipeGraph.from_dict(
                            json.loads(recipe_path.read_text(encoding="utf-8"))
                        )
                        resources = {
                            item.artifact_ref: item
                            for item in (
                                *recipe.resources,
                                *(
                                    resource
                                    for node in recipe.nodes
                                    for step in node.steps
                                    for resource in step.resources
                                ),
                            )
                            if item.artifact_ref
                        }
                        for resource_ref, resource in resources.items():
                            add(
                                run_owner,
                                {
                                    "artifact_ref": resource_ref,
                                    "sha256": str(resource.content_hash).removeprefix(
                                        "sha256:"
                                    ),
                                },
                                kind="cv_recipe_resource",
                            )
                    except Exception as exc:
                        logger.warning(
                            "Could not enumerate CV recipe resources for %s: %s",
                            run.get("run_id"),
                            exc,
                        )

        from .image_asset_inventory import extend_image_asset_inventory

        extend_image_asset_inventory(assets, project_dir=project_dir, artifact_root_rel=artifact_root_rel)
        return assets

    @staticmethod
    def _asset_payload(
        owner: str,
        raw: Dict[str, Any],
        *,
        kind: str = "",
    ) -> Dict[str, Any]:
        source = raw.get("source") if isinstance(raw.get("source"), dict) else {}
        lifecycle = (
            raw.get("lifecycle") if isinstance(raw.get("lifecycle"), dict) else {}
        )
        item = {
            "owner": owner,
            "kind": raw.get("kind") or kind,
            "role": raw.get("role"),
            "artifact_ref": raw.get("artifact_ref") or raw.get("ref"),
            "path": raw.get("path") or raw.get("image_path"),
            "mime": raw.get("mime") or raw.get("media_type"),
            "sha256": raw.get("sha256") or raw.get("content_hash"),
            "size_px": _deepcopy_dict(raw.get("size_px")),
            "source": _deepcopy_dict(source),
            "lifecycle": _deepcopy_dict(lifecycle),
        }
        return _drop_empty(item)


def _iter_dicts(value: Any) -> Iterable[Dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [entry for entry in value if isinstance(entry, dict)]


def _deepcopy_dict(value: Any) -> Dict[str, Any]:
    return copy.deepcopy(value) if isinstance(value, dict) else {}


def _deepcopy_list(value: Any) -> List[Any]:
    return copy.deepcopy(value) if isinstance(value, list) else []


def _copy_present(source: Dict[str, Any], keys: List[str]) -> Dict[str, Any]:
    result: Dict[str, Any] = {}
    for key in keys:
        if key in source:
            result[key] = copy.deepcopy(source[key])
    return result


def _is_selection_area_payload(element: Dict[str, Any]) -> bool:
    if str(element.get("element_type") or "").strip() == "selection_area":
        return True
    props = _deepcopy_dict(element.get("properties"))
    return str(props.get("entity_kind") or "").strip() == "selection_area"


def _selection_area_source_mode(element: Dict[str, Any]) -> str:
    props = _deepcopy_dict(element.get("properties"))
    area_payload = _deepcopy_dict(props.get("selection_area"))
    return str(
        props.get("source_mode")
        or area_payload.get("source_mode")
        or "geometry_only"
    )


def _selection_area_export_summary(
    element: Dict[str, Any],
    *,
    element_by_id: Dict[str, Dict[str, Any]],
    owned_feature_ids: List[str],
) -> Dict[str, Any]:
    child_ids = [
        str(child_id or "").strip()
        for child_id in list(element.get("children_ids") or [])
        if str(child_id or "").strip()
    ]
    child_image_series_count = 0
    for child_id in child_ids:
        child = element_by_id.get(child_id)
        if child:
            child_image_series_count += len(list(_iter_dicts(child.get("image_series"))))
    props = _deepcopy_dict(element.get("properties"))
    area_payload = _deepcopy_dict(props.get("selection_area"))
    automation = _deepcopy_dict(area_payload.get("automation"))
    return _drop_empty(
        {
            "enabled": True,
            "source_mode": _selection_area_source_mode(element),
            "child_element_ids": child_ids,
            "owned_image_feature_ids": list(owned_feature_ids),
            "child_image_series_count": child_image_series_count,
            "automation": automation,
        }
    )


def _asset_identity(payload: Dict[str, Any]) -> tuple[str, str, str, str]:
    return (
        str(payload.get("artifact_ref") or payload.get("ref") or "").strip(),
        str(payload.get("path") or payload.get("image_path") or "").strip(),
        str(payload.get("kind") or "").strip(),
        str(payload.get("role") or "").strip(),
    )


def _drop_empty(payload: Dict[str, Any]) -> Dict[str, Any]:
    return {
        key: value
        for key, value in payload.items()
        if value not in (None, "", {}, [])
    }
