from __future__ import annotations

import json
import logging
import os
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict

from screen_selector.cv.result_store.contracts import ResultManifest
from screen_selector.selector.persistence.artifact_index_validator import (
    ArtifactValidationReport,
    ArtifactIndexValidator,
)
from project_core.storage import ArtifactStore
from .save_cancellation import AutosaveSuperseded
from .project_location import MAX_PROJECT_JSON_BYTES
from screen_selector.selector.persistence.diagnostic_reports import DiagnosticsSummary
from screen_selector.selector.persistence.feature_issue_projection import (
    feature_issue_projection_from_payload,
)
from screen_selector.selector.persistence.project_cv_store import ManifestIndex

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ProjectPackageWriteResult:
    ok: bool
    manifest_rel_path: str = ""
    manifest_index: ManifestIndex | None = None
    error: str = ""


class ProjectPackageWriter:
    """Finalizes and writes the canonical selector project package."""

    def __init__(
        self,
        *,
        filepath: str,
        project_dir: str,
        artifact_dir_name: str,
        artifact_store: ArtifactStore,
        save_profile_payload: Dict[str, Any] | None = None,
        publish_artifacts: Callable[[Path], object] | None = None,
        commit_artifacts: Callable[[object], None] | None = None,
        rollback_artifacts: Callable[[object], None] | None = None,
        prepare_canonical_commit: Callable[[object, Path], None] | None = None,
        post_publish_artifact_store_factory: Callable[[], ArtifactStore] | None = None,
        check_current: Callable[[], None] | None = None,
    ) -> None:
        self.filepath = str(filepath or "")
        self.project_dir = str(project_dir or "")
        self.artifact_dir_name = str(artifact_dir_name or "")
        self.artifact_store = artifact_store
        self.save_profile_payload = dict(save_profile_payload or {})
        self.publish_artifacts = publish_artifacts
        self.commit_artifacts = commit_artifacts
        self.rollback_artifacts = rollback_artifacts
        self.prepare_canonical_commit = prepare_canonical_commit
        self.post_publish_artifact_store_factory = post_publish_artifact_store_factory
        self.check_current = check_current

    def finalize_and_write(
        self,
        *,
        root_dict: Dict[str, Any],
        manifest: ResultManifest,
        regions_dict: Dict[str, Any],
        source_images_write_report: Dict[str, Any],
        domain_write_report: Dict[str, Any] | None = None,
        timeline_selection_payload: Dict[str, Any] | None = None,
    ) -> ProjectPackageWriteResult:
        manifest_rel_path = ""
        manifest_index: ManifestIndex | None = None
        tmp_path: Path | None = None
        publication: object | None = None
        canonical_published = False
        try:
            if "camera_calibration_library" in root_dict:
                from camera_calibration.application.library import CalibrationLibrary
                CalibrationLibrary.from_dict(root_dict["camera_calibration_library"])
            if self.check_current is not None:
                self.check_current()
            manifest_rel_path, manifest_index = self._write_manifest_if_needed(
                root_dict,
                manifest,
            )
            self._store_typed_top_level_sections(
                root_dict,
                timeline_selection_payload=timeline_selection_payload,
            )
            from screen_selector.cv.delivery_contracts import project_cv_delivery_profile

            root_dict["cv_delivery"] = project_cv_delivery_profile(root_dict).to_dict()
            root_dict["regions"] = regions_dict
            root_dict["metadata"] = self._build_metadata(
                source_images_write_report=source_images_write_report,
                domain_write_report=domain_write_report,
                feature_validation_report=feature_issue_projection_from_payload(
                    root_dict
                ),
            )
            if self._validates_published_tree():
                # The published tree is validated after publication and that
                # report alone gates the commit (_require_material_integrity).
                # A pass over the same immutable files before publication only
                # produced a report the published one replaced unread; on a
                # large project it re-read the whole package once more.
                root_dict["metadata"]["artifact_validation_report"] = (
                    ArtifactValidationReport(status_override="pending").to_dict()
                )
            else:
                root_dict["metadata"]["artifact_validation_report"] = (
                    ArtifactIndexValidator(
                        project_dir=self.project_dir,
                        artifact_dir_name=self.artifact_dir_name,
                        artifact_store=self.artifact_store,
                    ).validate_project_payload(root_dict)
                )
            self._store_save_diagnostics_summary(root_dict)

            tmp_path = self._write_project_json_tmp(root_dict)
            # Once publication starts it must commit or roll back as one unit.
            if self.check_current is not None:
                self.check_current()
            if callable(self.publish_artifacts):
                publication = self.publish_artifacts(tmp_path)
                self._store_final_artifact_validation_report(root_dict)
                self._store_save_diagnostics_summary(root_dict)
                self._require_material_integrity(root_dict)
                self._discard_tmp_path(tmp_path)
                tmp_path = self._write_project_json_tmp(root_dict)
                if publication is not None and callable(self.prepare_canonical_commit):
                    self.prepare_canonical_commit(publication, tmp_path)
            tmp_path.replace(self.filepath)
            canonical_published = True
            if publication is not None and callable(self.commit_artifacts):
                self.commit_artifacts(publication)
            logger.info("Annotations saved to %s", self.filepath)
            return ProjectPackageWriteResult(
                ok=True,
                manifest_rel_path=manifest_rel_path,
                manifest_index=manifest_index,
            )
        except AutosaveSuperseded:
            self._discard_tmp_path(tmp_path)
            raise
        except IOError as exc:
            if not canonical_published:
                self._rollback_publication(publication)
            self._discard_tmp_path(tmp_path)
            logger.error("Error saving annotations to %s: %s", self.filepath, exc)
            return ProjectPackageWriteResult(
                ok=False,
                manifest_rel_path=manifest_rel_path,
                manifest_index=manifest_index,
                error=str(exc),
            )
        except Exception as exc:
            if not canonical_published:
                self._rollback_publication(publication)
            self._discard_tmp_path(tmp_path)
            logger.error("An unexpected error occurred during saving: %s", exc)
            return ProjectPackageWriteResult(
                ok=False,
                manifest_rel_path=manifest_rel_path,
                manifest_index=manifest_index,
                error=str(exc),
            )

    def _validates_published_tree(self) -> bool:
        return callable(self.publish_artifacts) and callable(
            self.post_publish_artifact_store_factory
        )

    def _rollback_publication(self, publication: object | None) -> None:
        if publication is None or not callable(self.rollback_artifacts):
            return
        try:
            self.rollback_artifacts(publication)
        except Exception:
            logger.exception("Could not roll back published project artifacts")

    def _store_typed_top_level_sections(
        self,
        root_dict: Dict[str, Any],
        *,
        timeline_selection_payload: Dict[str, Any] | None,
    ) -> None:
        save_profile = dict(self.save_profile_payload or {})
        root_dict["save_profile"] = save_profile
        if timeline_selection_payload is not None:
            root_dict["timeline_selection"] = dict(timeline_selection_payload)
        else:
            root_dict.pop("timeline_selection", None)

    def _write_project_json_tmp(self, root_dict: Dict[str, Any]) -> Path:
        target = Path(self.filepath)
        tmp_path = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
        created = False
        try:
            with tmp_path.open("x", encoding="utf-8") as stream:
                created = True
                stream.write(json.dumps(root_dict, ensure_ascii=False, allow_nan=False,
                                        separators=(",", ":")))
                stream.flush()
                if os.fstat(stream.fileno()).st_size > MAX_PROJECT_JSON_BYTES:
                    raise ValueError("Project JSON exceeds the 32 MiB read/write limit")
                os.fsync(stream.fileno())
        except BaseException:
            if created:
                self._discard_tmp_path(tmp_path)
            raise
        return tmp_path

    def _require_material_integrity(self, root_dict: Dict[str, Any]) -> None:
        report = root_dict["metadata"]["artifact_validation_report"]
        # Incomplete authoring remains saveable. Broken persisted material does
        # not: publishing its references would destroy the last coherent save.
        failures = (
            "missing_artifacts",
            "hash_mismatches",
            "read_errors",
            "absolute_paths",
        )
        if report.get("error") or any(report.get(key) for key in failures):
            diagnostic = {
                "destination": self.filepath,
                "error": str(report.get("error") or "")[:512],
                "failure_counts": {key: len(report.get(key) or ()) for key in failures},
                "failures": {
                    key: [{name: str(row[name])[:512] for name in
                           ("kind", "ref", "artifact_ref", "path", "owner", "error")
                           if name in row}
                          for row in (report.get(key) or ())[:8]]
                    for key in failures
                },
            }
            logger.error("Project material validation rejected: %s",
                         json.dumps(diagnostic, ensure_ascii=True))
            raise ValueError(
                "Project material validation failed; previous save preserved"
            )

    @staticmethod
    def _discard_tmp_path(tmp_path: Path | None) -> None:
        if tmp_path is None:
            return
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except Exception as exc:
            logger.debug(
                "Could not discard temporary project file %s: %s", tmp_path, exc
            )

    def _write_manifest_if_needed(
        self,
        root_dict: Dict[str, Any],
        manifest: ResultManifest,
    ) -> tuple[str, ManifestIndex | None]:
        if not manifest.selections and not manifest.cv_runs:
            return "", None

        manifest_path = self.artifact_store.write_manifest(
            "result_manifest",
            manifest.to_dict(),
            expected_current_digest=None,
        )
        manifest_rel_path = os.path.join(
            self.artifact_dir_name,
            "manifests",
            os.path.basename(manifest_path),
        ).replace("\\", "/")
        manifest_index = ManifestIndex(
            manifest=manifest,
            selections_by_id={
                entry.selection_id: entry for entry in manifest.selections
            },
            runs_by_id={entry.run_id: entry for entry in manifest.cv_runs},
        )
        root_dict["cv_result_manifest_path"] = manifest_rel_path
        return manifest_rel_path, manifest_index

    def _store_final_artifact_validation_report(
        self,
        root_dict: Dict[str, Any],
    ) -> None:
        if not callable(self.post_publish_artifact_store_factory):
            return
        try:
            artifact_store = self.post_publish_artifact_store_factory()
            report = ArtifactIndexValidator(
                project_dir=self.project_dir,
                artifact_dir_name=self.artifact_dir_name,
                artifact_store=artifact_store,
            ).validate_project_payload(root_dict)
        except Exception as exc:
            logger.error("Post-publish artifact validation failed: %s", exc)
            report = ArtifactValidationReport(
                error=str(exc),
                status_override="error",
            ).to_dict()
        metadata = root_dict.setdefault("metadata", {})
        if isinstance(metadata, dict):
            metadata["artifact_validation_report"] = report

    def _store_save_diagnostics_summary(
        self,
        root_dict: Dict[str, Any],
    ) -> None:
        metadata = root_dict.setdefault("metadata", {})
        if not isinstance(metadata, dict):
            return
        reports = [
            metadata.get("source_images_write_report"),
            metadata.get("domain_write_report"),
            metadata.get("feature_validation_report"),
            metadata.get("artifact_validation_report"),
        ]
        metadata["save_diagnostics_summary"] = DiagnosticsSummary.from_reports(
            reports
        ).to_dict()

    def _build_metadata(
        self,
        *,
        source_images_write_report: Dict[str, Any],
        domain_write_report: Dict[str, Any] | None,
        feature_validation_report: Dict[str, Any] | None,
    ) -> Dict[str, Any]:
        metadata = {
            "source_images_write_report": dict(source_images_write_report or {}),
            "domain_write_report": dict(domain_write_report or {}),
            "feature_validation_report": dict(feature_validation_report or {}),
        }
        return metadata
