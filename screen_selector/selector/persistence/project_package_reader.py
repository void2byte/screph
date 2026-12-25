from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from dataclasses import dataclass, field, replace
from typing import Any, Dict

from schemas.project_validation import validate_canonical_project_schema
from .project_location import read_project_document, safe_project_path

from screen_selector.selector.persistence.project_cv_store import (
    ManifestIndex,
    build_project_artifact_rel_path,
    load_result_manifest,
)
from screen_selector.selector.persistence.serializers import (
    PROJECT_JSON_ROLE_CANONICAL,
    PROJECT_JSON_ROLE_TREE_MODULE,
)
from screen_selector.selector.domain.semantic_command_audit import (
    compact_properties_for_project,
)
from screen_selector.selector.persistence.feature_schema_validation import (
    validate_feature_payloads_schema,
)
from screen_selector.selector.persistence.project_geometry_validation import (
    validate_current_project_geometry_payloads,
)
from screen_selector.selector.persistence.result_project_adapter import (
    RESULT_PROJECT_JSON_ROLE,
    resolve_result_project_source,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ProjectPackageReadResult:
    ok: bool
    payload: Dict[str, Any] = field(default_factory=dict)
    project_dir: str = ""
    canonical_project_path: str = ""
    canonical_content_sha256: str = ""
    entry_project_path: str = ""
    artifact_root_rel: str = ""
    manifest_rel_path: str = ""
    manifest_index: ManifestIndex | None = None
    metadata: Dict[str, Any] = field(default_factory=dict)
    context: Dict[str, Any] = field(default_factory=dict)
    capture_context: Dict[str, Any] = field(default_factory=dict)
    regions: Dict[str, Any] = field(default_factory=dict)
    save_profile: Dict[str, Any] = field(default_factory=dict)
    feature_output_profile: Dict[str, Any] = field(default_factory=dict)
    timeline_selection: Dict[str, Any] = field(default_factory=dict)
    base_screenshot_rel_path: str = ""
    error: str = ""
    error_detail: str = ""


class ProjectPackageReader:
    """Reads canonical selector project package metadata and manifest context."""

    def read(self, filepath: str, *, expected_entry_sha256=None) -> ProjectPackageReadResult:
        from .current_project_lock import current_project_lock
        from .material_sidecar_transaction import recover_temporal_material
        from .project_artifact_storage_preparer import ProjectArtifactStoragePreparer

        try:
            if not filepath:
                raise ValueError("Project path must not be empty")
            # Validate links before resolving, and use this one absolute entry
            # representation for recovery, package paths and the load receipt.
            filepath = os.fspath(safe_project_path(filepath))
            with current_project_lock(filepath):
                recover_temporal_material(Path(filepath))
                _, artifact_root = (
                    ProjectArtifactStoragePreparer.artifact_storage_for_project(
                        filepath
                    )
                )
                ProjectArtifactStoragePreparer.recover_interrupted_publication(
                    canonical_path=filepath, artifact_dir_path=artifact_root
                )
                return self._read_unlocked(filepath, expected_entry_sha256=expected_entry_sha256)
        except (OSError, ValueError, RuntimeError) as exc:
            return ProjectPackageReadResult(
                ok=False, error="project_recovery_or_read_failed", error_detail=str(exc)
            )

    def _read_unlocked(self, filepath: str, *, allow_descriptor: bool = True,
                       expected_entry_sha256=None) -> ProjectPackageReadResult:
        path = str(filepath or "")
        try:
            payload, content_digest = read_project_document(Path(path))
            if expected_entry_sha256 is not None and content_digest != expected_entry_sha256:
                raise ValueError("project_load_entry_changed")
        except FileNotFoundError:
            logger.error("File not found: %s", path)
            return ProjectPackageReadResult(ok=False, error="file_not_found")
        except json.JSONDecodeError:
            logger.error("JSON decoding error in file: %s", path)
            return ProjectPackageReadResult(ok=False, error="json_decode_error")
        except (ValueError, OSError) as exc:
            return ProjectPackageReadResult(ok=False, error="invalid_project_payload", error_detail=str(exc))

        if not isinstance(payload, dict):
            logger.error("File %s does not contain a JSON object project payload.", path)
            return ProjectPackageReadResult(ok=False, error="invalid_project_payload")
        json_role = str(payload.get("json_role") or PROJECT_JSON_ROLE_CANONICAL).strip()
        if not allow_descriptor and json_role != PROJECT_JSON_ROLE_CANONICAL:
            return ProjectPackageReadResult(ok=False, error="result_project_source_is_not_canonical")
        if json_role == RESULT_PROJECT_JSON_ROLE:
            try:
                source_path = resolve_result_project_source(path, payload)
            except (OSError, TypeError, ValueError) as exc:
                return ProjectPackageReadResult(
                    ok=False,
                    error="invalid_result_project_descriptor",
                    error_detail=str(exc),
                )
            from .material_sidecar_transaction import recover_temporal_material
            from .project_artifact_storage_preparer import (
                ProjectArtifactStoragePreparer,
            )

            recover_temporal_material(source_path)
            _, artifact_root = (
                ProjectArtifactStoragePreparer.artifact_storage_for_project(
                    os.fspath(source_path)
                )
            )
            ProjectArtifactStoragePreparer.recover_interrupted_publication(
                canonical_path=os.fspath(source_path), artifact_dir_path=artifact_root
            )
            source_result = self._read_unlocked(os.fspath(source_path), allow_descriptor=False)
            if not source_result.ok:
                return source_result
            return replace(source_result, entry_project_path=path)
        removed_field = self._find_removed_field(payload)
        if removed_field:
            detail = f"{removed_field}: removed field is not supported"
            logger.error("Project %s contains a removed field: %s", path, detail)
            return ProjectPackageReadResult(
                ok=False,
                error="project_schema_validation_error",
                error_detail=detail,
            )

        if json_role and json_role != PROJECT_JSON_ROLE_CANONICAL:
            if json_role == PROJECT_JSON_ROLE_TREE_MODULE:
                logger.error(
                    "File %s is a tree module export, not a canonical project. "
                    "Open the main project JSON.",
                    path,
                )
                return ProjectPackageReadResult(
                    ok=False,
                    error="tree_module_json_role_not_project",
                )
            logger.error(
                "File %s has json_role=%s and is not a canonical project JSON.",
                path,
                json_role,
            )
            return ProjectPackageReadResult(ok=False, error="non_canonical_json_role")

        schema_error = self._project_schema_validation_error(payload)
        if schema_error:
            logger.error(
                "File %s fails canonical project schema validation: %s",
                path,
                schema_error,
            )
            return ProjectPackageReadResult(
                ok=False,
                error="project_schema_validation_error",
                error_detail=schema_error,
            )

        feature_schema_errors = validate_feature_payloads_schema(
            payload,
            feature_schema_version="0.2.0",
        )
        if feature_schema_errors:
            logger.error(
                "File %s fails kind-specific feature schema validation: %s",
                path,
                feature_schema_errors[0],
            )
            return ProjectPackageReadResult(
                ok=False,
                error="feature_schema_validation_error",
            )

        geometry_errors = validate_current_project_geometry_payloads(
            payload,
            max_errors=1,
        )
        if geometry_errors:
            return ProjectPackageReadResult(
                ok=False,
                error="project_geometry_validation_error",
                error_detail=geometry_errors[0],
            )

        self._compact_embedded_element_payloads(payload, path)

        project_dir = os.path.dirname(path)
        artifact_root_rel = str(payload.get("artifact_root") or "").strip()
        manifest_rel_path = str(payload.get("cv_result_manifest_path") or "").strip()
        manifest_index = self._load_manifest_index(project_dir, manifest_rel_path)
        metadata = self._dict_payload(payload.get("metadata"))
        context = self._dict_payload(payload.get("context"))
        capture_context = self._capture_context_payload(payload)
        regions = self._dict_payload(payload.get("regions"))
        save_profile = self._dict_payload(payload.get("save_profile"))
        feature_output_profile = self._feature_output_profile_payload(
            payload,
            save_profile,
        )
        timeline_selection = self._dict_payload(payload.get("timeline_selection"))
        base_screenshot_rel_path = self._base_screenshot_rel_path(
            context=context,
            capture_context=capture_context,
            artifact_root_rel=artifact_root_rel,
        )

        return ProjectPackageReadResult(
            ok=True,
            payload=payload,
            project_dir=project_dir,
            canonical_project_path=path,
            canonical_content_sha256=content_digest,
            entry_project_path=path,
            artifact_root_rel=artifact_root_rel,
            manifest_rel_path=manifest_rel_path,
            manifest_index=manifest_index,
            metadata=metadata,
            context=context,
            capture_context=capture_context,
            regions=regions,
            save_profile=save_profile,
            feature_output_profile=feature_output_profile,
            timeline_selection=timeline_selection,
            base_screenshot_rel_path=base_screenshot_rel_path,
        )

    @staticmethod
    def _dict_payload(value: Any) -> Dict[str, Any]:
        return dict(value) if isinstance(value, dict) else {}

    @classmethod
    def _find_removed_field(cls, value: Any, path: str = "$") -> str:
        removed = {"voice_annotation_text", "main_annotation", "legacy_runs"}
        if isinstance(value, dict):
            for key, nested in value.items():
                child_path = f"{path}.{key}"
                if str(key) in removed:
                    return child_path
                found = cls._find_removed_field(nested, child_path)
                if found:
                    return found
        elif isinstance(value, list):
            for index, nested in enumerate(value):
                found = cls._find_removed_field(nested, f"{path}[{index}]")
                if found:
                    return found
        return ""

    @staticmethod
    def _compact_embedded_element_payloads(
        payload: Dict[str, Any],
        path: str,
    ) -> None:
        histories_compacted = 0
        write_reports_removed = 0
        for element in payload.get("gui_elements") or []:
            if not isinstance(element, dict):
                continue
            if isinstance(element.get("properties"), dict):
                before = element.get("properties")
                after = compact_properties_for_project(before)
                if before != after:
                    histories_compacted += 1
                if after:
                    element["properties"] = after
                else:
                    element.pop("properties", None)
            for entry in element.get("image_series") or []:
                if isinstance(entry, dict) and "write_report" in entry:
                    entry.pop("write_report", None)
                    write_reports_removed += 1
        if histories_compacted:
            logger.warning(
                "Project %s had verbose semantic command history entries; "
                "compacted %s element payloads.",
                path,
                histories_compacted,
            )
        if write_reports_removed:
            logger.warning(
                "Project %s had embedded image_series write reports; removed %s.",
                path,
                write_reports_removed,
            )

    @staticmethod
    def _feature_output_profile_payload(
        payload: Dict[str, Any],
        save_profile: Dict[str, Any],
    ) -> Dict[str, Any]:
        return ProjectPackageReader._dict_payload(
            save_profile.get("feature_output_profile")
        )

    @classmethod
    def _project_schema_validation_error(cls, payload: Dict[str, Any]) -> str:
        try:
            errors = validate_canonical_project_schema(payload, max_errors=1)
            return errors[0] if errors else ""
        except Exception as exc:
            return str(exc)[:2048]

    @staticmethod
    def _capture_context_payload(
        payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        capture_context = ProjectPackageReader._dict_payload(
            payload.get("capture_context")
        )
        if not capture_context.get("source_images"):
            candidate = payload.get("source_images")
            if isinstance(candidate, list) and candidate:
                capture_context["source_images"] = [
                    dict(entry) for entry in candidate if isinstance(entry, dict)
                ]
        return capture_context

    @staticmethod
    def _base_screenshot_rel_path(
        *,
        context: Dict[str, Any],
        capture_context: Dict[str, Any],
        artifact_root_rel: str,
    ) -> str:
        base_screenshot_rel_path = str(context.get("base_screenshot_path") or "")
        if base_screenshot_rel_path:
            return base_screenshot_rel_path

        source_images_for_load = capture_context.get("source_images")
        if not isinstance(source_images_for_load, list):
            return ""
        primary_source = None
        for source in source_images_for_load:
            if isinstance(source, dict) and source.get("is_primary"):
                primary_source = source
                break
        if primary_source is None:
            primary_source = next(
                (
                    source
                    for source in source_images_for_load
                    if isinstance(source, dict)
                ),
                None,
            )
        if not isinstance(primary_source, dict):
            return ""
        primary_artifact_ref = str(
            primary_source.get("artifact_ref") or primary_source.get("ref") or ""
        ).strip()
        artifact_path = (
            build_project_artifact_rel_path(artifact_root_rel, primary_artifact_ref)
            if artifact_root_rel and primary_artifact_ref
            else ""
        )
        return str(
            primary_source.get("path")
            or primary_source.get("source_image_ref")
            or artifact_path
            or ""
        )

    @staticmethod
    def _load_manifest_index(
        project_dir: str,
        manifest_rel_path: str,
    ) -> ManifestIndex | None:
        if not manifest_rel_path:
            return None
        try:
            return load_result_manifest(project_dir, manifest_rel_path)
        except Exception as exc:
            logger.error("Error while loading the CV result manifest: %s", exc)
            return None
