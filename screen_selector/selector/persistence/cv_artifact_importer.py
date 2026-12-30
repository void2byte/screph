from __future__ import annotations

import datetime
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional


from project_core.paths import resolve_project_artifact_root
from project_core.storage import ArtifactRecord, ArtifactStore
from project_core.storage_import import ImmutableImport
from screen_selector.selector.domain.models import ImageAnnotationEntry, ScreenElement
from screen_selector.cv.result_store.contracts import (
    ArtifactEnvelope,
    CvRunOutputs,
    CvRunRecord,
    ExtraOutputRecord,
    ResultManifest,
    SourceSelection,
    cv_output_coordinate_contract,
)
from screen_selector.selector.persistence.artifact_refs import (
    build_run_artifact_layout,
    sanitize_artifact_part,
)
from screen_selector.selector.persistence.project_cv_store import (
    CvMetadataView,
    ManifestIndex,
    build_project_artifact_rel_path,
    collect_manifest_resource_refs,
)
from screen_selector.selector.persistence.write_report import WriteReport

logger = logging.getLogger(__name__)


@dataclass
class CvArtifactImportContext:
    artifact_dir_name: str
    artifact_store: ArtifactStore
    manifest: ResultManifest
    selection_ids: set[str]
    run_ids: set[str]
    regions_dict: Dict[str, Any]
    source_project_dir: str = ""
    source_artifact_root_rel: str = ""
    source_manifest: Callable[[], ManifestIndex | None] = lambda: None


class CvArtifactImporter:
    """Imports runtime CV bundles into the canonical project artifact package."""

    def __init__(self, context: CvArtifactImportContext) -> None:
        self.context = context
        from .cv_import_image_evidence import CVImportImageEvidence

        self.image_evidence = CVImportImageEvidence()

    @staticmethod
    def ensure_json_result_envelope(
        payload: Dict[str, Any] | None,
        *,
        json_role: str,
        schema_version_semver: str = "0.1.0",
    ) -> Dict[str, Any]:
        result = dict(payload or {})
        result.setdefault("json_role", json_role)
        result.setdefault("schema_version_semver", schema_version_semver)
        result.setdefault("producer", "Screph")
        result.setdefault(
            "created_at",
            datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )
        return result

    @staticmethod
    def _project_artifact_rel_path(artifact_dir_name: str, artifact_ref: str) -> str:
        return build_project_artifact_rel_path(artifact_dir_name, artifact_ref)

    @staticmethod
    def _element_bbox_payload(element_obj: ScreenElement) -> Dict[str, Any]:
        return {
            "x": int(getattr(element_obj, "x1", 0) or 0),
            "y": int(getattr(element_obj, "y1", 0) or 0),
            "w": int(getattr(element_obj, "width", 0) or 0),
            "h": int(getattr(element_obj, "height", 0) or 0),
        }

    @staticmethod
    def infer_output_kind(
        series_entry_obj: ImageAnnotationEntry,
        series_entry_data: Dict[str, Any],
        cv_metadata: Dict[str, Any],
    ) -> str:
        metadata_view = CvMetadataView.from_mapping(cv_metadata)
        for candidate in (
            series_entry_data.get("output_kind"),
            getattr(series_entry_obj, "output_kind", ""),
            metadata_view.primary_output_kind,
        ):
            text = str(candidate or "").strip()
            if text:
                return text
        annotation = str(series_entry_data.get("annotation") or "").strip().lower()
        if annotation.startswith("cv_mask"):
            return "mask"
        return "cutout"

    @staticmethod
    def _load_json_file(path_value: str) -> Dict[str, Any]:
        path = Path(str(path_value or "").strip())
        if not str(path) or not path.exists():
            return {}
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            return payload if isinstance(payload, dict) else {}
        except Exception as exc:
            logger.debug("Could not load CV JSON payload from %s: %s", path, exc)
            return {}

    def _copy_existing_artifact_record(
        self,
        artifact_ref: str,
        *,
        source_root: str = "",
        source_path: str = "",
        media_type: str = "",
        metadata: Optional[Dict[str, Any]] = None,
        write_report: Optional[WriteReport] = None,
        report_kind: str = "",
        report_role: str = "",
    ) -> Optional[ArtifactRecord]:
        if not artifact_ref:
            return None
        candidate_path = ""
        if source_path:
            candidate_path = source_path
        elif source_root:
            candidate_path = str(Path(source_root) / artifact_ref)
        if not candidate_path or not Path(candidate_path).exists():
            if write_report is not None and (candidate_path or source_root or source_path):
                write_report.warn(
                    "artifact_source_missing",
                    kind=report_kind or "artifact",
                    artifact_ref=artifact_ref,
                    source_path=candidate_path,
                )
            return None
        try:
            source = Path(candidate_path).expanduser().resolve(strict=True)
            from screen_selector.cv.image_artifacts.reader import is_image_view
            if is_image_view(source) or source.parent.name == "image_objects":
                record = self.image_evidence.copy(
                    source, self.context.artifact_store, producer="data_manager", metadata=metadata,
                )
            else:
                record = self.context.artifact_store.write_file(
                    artifact_ref, source, media_type=str(media_type or "application/octet-stream"),
                    file_ext=source.suffix.lstrip("."), producer="data_manager",
                    metadata=dict(metadata or {}),
                )
            if write_report is not None:
                write_report.add_artifact(
                    report_kind or artifact_ref,
                    record,
                    path=str(self.context.artifact_store.resolve_ref(record.artifact_ref)),
                    role=report_role,
                )
            return record
        except Exception as exc:
            if write_report is not None:
                write_report.warn(
                    "artifact_copy_failed",
                    kind=report_kind or "artifact",
                    artifact_ref=artifact_ref,
                    source_path=candidate_path,
                    error=str(exc),
                )
            return None

    def _image_size_px_for_artifact(self, artifact_ref: str) -> Dict[str, int]:
        try:
            path = self.context.artifact_store.resolve_ref(artifact_ref)
            return self.image_evidence.dimensions(path)
        except Exception as exc:
            logger.debug(
                "Could not inspect CV artifact image size %s: %s",
                artifact_ref,
                exc,
            )
            return {}

    def _asset_envelope_from_copied_record(
        self,
        record: ArtifactRecord,
        *,
        kind: str,
        role: str,
        source_image_artifact_ref: str = "",
        metadata: Optional[Dict[str, Any]] = None,
        original_asset: Optional[Dict[str, Any]] = None,
        source_root: str = "",
        write_report: Optional[WriteReport] = None,
    ) -> ArtifactEnvelope:
        from .cv_spatial_import import import_coordinate_contract

        original_asset = original_asset or {}
        size_px = self._image_size_px_for_artifact(record.artifact_ref)
        coordinate_contract = import_coordinate_contract(
            original_asset, record, source_root=source_root,
            target_store=self.context.artifact_store, write_report=write_report,
            image_evidence=self.image_evidence,
        )
        if not coordinate_contract and str(record.media_type or "").startswith("image/"):
            coordinate_contract = cv_output_coordinate_contract(
                output_kind=kind,
                image_size_px=size_px,
                source_image_artifact_ref=source_image_artifact_ref,
            )
        return ArtifactEnvelope.from_record(
            record,
            kind=kind,
            role=role,
            size_px=size_px,
            coordinate_contract=coordinate_contract,
            source=original_asset.get("source"),
            lifecycle=original_asset.get("lifecycle"),
            metadata={**dict(original_asset.get("metadata") or {}), **dict(metadata or {})},
        )

    def _copy_extra_output_record(
        self,
        layout,
        item: Dict[str, Any],
        *,
        source_root: str,
        source_image_artifact_ref: str,
        output_assets: List[ArtifactEnvelope],
        write_report: Optional[WriteReport] = None,
    ) -> Optional[ExtraOutputRecord]:
        kind_name = str(item.get("kind") or "").strip()
        if not kind_name:
            return None
        raw_artifact_ref = str(item.get("artifact_ref") or item.get("ref") or "").strip()
        source_path = str(item.get("path") or "").strip()
        if not source_path and source_root and raw_artifact_ref:
            source_path = str(Path(source_root) / raw_artifact_ref)
        ext = (
            Path(raw_artifact_ref or str(item.get("path") or "")).suffix.lstrip(".")
            or "json"
        )
        item_metadata = dict(item.get("metadata") or {})
        resource_id = str(item_metadata.get("resource_id") or "").strip()
        if not resource_id:
            resource_id = Path(raw_artifact_ref or source_path).stem
        target_name = sanitize_artifact_part(
            resource_id or kind_name,
            fallback=kind_name,
        )
        target_ref = layout.extra_output_ref(target_name, file_ext=ext)
        occupied_refs = {
            str(getattr(asset, "artifact_ref", "") or "")
            for asset in output_assets
        }
        if target_ref in occupied_refs:
            suffix = 2
            while True:
                candidate = layout.extra_output_ref(
                    f"{target_name}_{suffix:03d}",
                    file_ext=ext,
                )
                if candidate not in occupied_refs:
                    target_ref = candidate
                    break
                suffix += 1
        record = self._copy_existing_artifact_record(
            target_ref,
            source_root=source_root,
            source_path=source_path,
            media_type=str(item.get("mime") or ""),
            metadata=item_metadata,
            write_report=write_report,
            report_kind=kind_name,
            report_role=str(item.get("role") or "extra_output"),
        )
        if record is None:
            return None
        extra_record = ExtraOutputRecord(
            kind=kind_name,
            artifact_ref=target_ref,
            mime=str(item.get("mime") or record.media_type or ""),
            role=str(item.get("role") or ""),
            label=str(item.get("label") or ""),
            metadata=item_metadata,
        )
        output_assets.append(
            self._asset_envelope_from_copied_record(
                record,
                kind=kind_name,
                role=str(item.get("role") or "extra_output"),
                source_image_artifact_ref=source_image_artifact_ref,
                metadata=item_metadata,
                original_asset=item,
                source_root=source_root,
                write_report=write_report,
            )
        )
        return extra_record

    def _keep_unread_run(
        self,
        series_entry_data: Dict[str, Any],
        write_report: WriteReport,
    ) -> Dict[str, Any] | None:
        """Carry a stored run over unchanged when the loader could not read it.

        Loading only warns about such a run (for example, its recipe has another
        version) and leaves the entry without metadata. Importing that entry
        would replace the stored picture, recipe and data by an empty run.
        """
        run_id = str(series_entry_data.get("cv_run_id") or "").strip()
        index = self.context.source_manifest() if run_id else None
        run = index.runs_by_id.get(run_id) if index is not None else None
        selection = index.selections_by_id.get(run.selection_id) if run is not None else None
        if selection is None:
            return None
        if run_id not in self.context.run_ids:
            try:
                self._copy_stored_run(run, selection)
            except (OSError, RuntimeError, ValueError) as exc:
                write_report.warn("stored_cv_run_not_kept", cv_run_id=run_id, error=str(exc))
                return None
            if selection.selection_id not in self.context.selection_ids:
                self.context.manifest.selections.append(selection)
                self.context.selection_ids.add(selection.selection_id)
            self.context.manifest.cv_runs.append(run)
            self.context.run_ids.add(run_id)
        output_kind = run.outputs.primary_output_kind
        return self._project_entry(
            series_entry_data,
            run_id=run_id,
            region_id=str(series_entry_data.get("region_id") or "").strip(),
            primary_artifact_ref=next(
                (asset.artifact_ref for asset in run.outputs.assets if asset.kind == output_kind), ""
            ),
            output_kind=output_kind,
            config_snapshot_ref=run.config_snapshot_ref,
            write_report=write_report,
        )

    def _copy_stored_run(self, run: CvRunRecord, selection: SourceSelection) -> None:
        """Copy every file a stored run names; a damaged run raises before any copy."""
        from screen_selector.cv.image_artifacts.writer import expand_image_refs

        source = ArtifactStore(resolve_project_artifact_root(
            self.context.source_project_dir, self.context.source_artifact_root_rel, require_exists=True,
        ))
        required = {ref: "" for ref in (run.config_snapshot_ref, run.execution_recipe_ref, run.metrics_ref) if ref}
        required.update({asset.artifact_ref: asset.sha256 for asset in run.outputs.assets})
        # The recipe names its resources only in its own file.
        documents = [
            json.loads(source.read_bytes(ref)) for ref in (run.config_snapshot_ref, run.execution_recipe_ref) if ref
        ]
        named = collect_manifest_resource_refs([selection, run, *documents]) | set(required)
        present = {ref for ref in named if ref in required or source.has_artifact(ref)}
        items = []
        for ref in sorted(expand_image_refs(source, present)):
            digest = source.current_digest(ref)
            expected = required.get(ref, "").removeprefix("sha256:")
            if digest is None or (expected and digest.removeprefix("sha256:") != expected):
                raise ValueError(f"stored CV artifact is missing or changed: {ref}")
            kept = self.context.artifact_store.current_digest(ref)
            if kept is None:
                items.append(ImmutableImport(ref, ref, digest))
            elif kept != digest:
                raise ValueError(f"another file already has the name of a stored CV artifact: {ref}")
        self.context.artifact_store.import_files(source.root_dir, items, producer="data_manager")

    def import_entry(
        self,
        series_entry_obj: ImageAnnotationEntry,
        series_entry_data: Dict[str, Any],
        element_obj: ScreenElement,
        entry_index: int,
    ) -> Dict[str, Any]:
        cv_metadata = series_entry_data.get("cv_metadata")
        if not isinstance(cv_metadata, dict) or not cv_metadata:
            cv_metadata = getattr(series_entry_obj, "cv_metadata", {}) or {}
        cv_metadata = dict(cv_metadata or {})
        metadata_view = CvMetadataView.from_mapping(
            cv_metadata,
            fallback_output_kind=str(
                series_entry_data.get("output_kind")
                or getattr(series_entry_obj, "output_kind", "")
                or ""
            ),
        )
        write_report = WriteReport.create()
        if not cv_metadata:
            kept = self._keep_unread_run(series_entry_data, write_report)
            if kept is not None:
                return kept
        source_write_report = (
            dict(cv_metadata.get("write_report") or {})
            if isinstance(cv_metadata.get("write_report"), dict)
            else {}
        )

        element_id = str(getattr(element_obj, "id", "") or "")
        run_id = str(
            series_entry_data.get("cv_run_id")
            or getattr(series_entry_obj, "cv_run_id", "")
            or metadata_view.run_id
            or f"run_{sanitize_artifact_part(element_id, fallback='element')}_{int(entry_index):03d}"
        ).strip()
        selection_id = str(
            cv_metadata.get("selection_id")
            or f"sel_{sanitize_artifact_part(element_id, fallback='element')}_{int(entry_index):03d}"
        ).strip()
        region_id = str(
            series_entry_data.get("region_id")
            or getattr(series_entry_obj, "region_id", "")
            or metadata_view.region_id
            or ""
        ).strip()
        config_snapshot = self.ensure_json_result_envelope(
            dict(cv_metadata.get("config_snapshot") or {}),
            json_role="cv_config_snapshot",
        )
        run_kind = str(
            cv_metadata.get("run_kind")
            or config_snapshot.get("run_kind")
            or "single_method"
        ).strip()
        method_key = str(
            cv_metadata.get("method_key")
            or config_snapshot.get("method_key")
            or cv_metadata.get("mode")
            or "cv"
        ).strip()
        runtime_name = str(
            cv_metadata.get("runtime") or config_snapshot.get("runtime") or ""
        ).strip()
        primary_output_kind = self.infer_output_kind(
            series_entry_obj,
            series_entry_data,
            cv_metadata,
        )
        source_kind = str(cv_metadata.get("source_kind") or "").strip() or (
            "element_region" if region_id else "element_view"
        )
        layout = build_run_artifact_layout(
            selection_id=selection_id,
            run_id=run_id,
            source_kind=source_kind,
            element_id=element_id,
            run_kind=run_kind,
            method_key=method_key,
            runtime=runtime_name,
        )
        source_root = str(cv_metadata.get("artifact_root") or "").strip()
        original_image_path = str(getattr(series_entry_obj, "image_path", "") or "")

        source_image_ref = ""
        source_record = self._copy_existing_artifact_record(
            layout.source_image_ref,
            source_root=source_root,
            source_path=str(cv_metadata.get("source_image_path") or ""),
            media_type="image/png",
            write_report=write_report,
            report_kind="source_image",
            report_role="source",
        )
        if source_record is not None:
            source_image_ref = source_record.artifact_ref
        elif original_image_path and Path(original_image_path).exists():
            source_record = self._copy_existing_artifact_record(
                layout.source_image_ref,
                source_path=original_image_path,
                media_type="image/png",
                write_report=write_report,
                report_kind="source_image",
                report_role="source",
            )
            if source_record is not None:
                source_image_ref = source_record.artifact_ref
        elif cv_metadata.get("source_image_ref") or cv_metadata.get("source_image_path"):
            write_report.warn(
                "source_image_unavailable",
                source_image_ref=str(cv_metadata.get("source_image_ref") or ""),
                source_image_path=str(cv_metadata.get("source_image_path") or ""),
            )

        from .cv_spatial_import import import_source_assets

        source_assets = import_source_assets(
            cv_metadata, source_root=source_root, target_store=self.context.artifact_store,
            image_evidence=self.image_evidence,
        )

        metrics_payload = dict(cv_metadata.get("metrics") or {})
        if not metrics_payload:
            metrics_payload = self._load_json_file(
                str(cv_metadata.get("metrics_path") or "")
            )
        if not metrics_payload and str(cv_metadata.get("metrics_ref") or "").strip():
            metrics_payload = self._load_json_file(
                str(Path(source_root) / str(cv_metadata.get("metrics_ref") or ""))
            )
        metrics_payload = self.ensure_json_result_envelope(
            metrics_payload,
            json_role="cv_metrics",
        )

        recipe_payload = dict(cv_metadata.get("execution_recipe") or {})
        if not recipe_payload:
            recipe_payload = dict(config_snapshot.get("execution_recipe_graph") or {})
        if not recipe_payload:
            recipe_path = str(cv_metadata.get("execution_recipe_path") or "").strip()
            recipe_ref = str(cv_metadata.get("execution_recipe_ref") or "").strip()
            if not recipe_path and source_root and recipe_ref:
                recipe_path = str(Path(source_root) / recipe_ref)
            if recipe_path:
                recipe_payload = self._load_json_file(recipe_path)
        if recipe_payload:
            config_snapshot["execution_recipe_graph"] = recipe_payload
            from screen_selector.cv.result_store.execution_recipe import (
                CVExecutionRecipeGraph,
            )

            recipe_graph = CVExecutionRecipeGraph.from_dict(recipe_payload)
            recipe_resources = {
                resource.artifact_ref: resource
                for resource in (
                    *recipe_graph.resources,
                    *(
                        item
                        for node in recipe_graph.nodes
                        for step in node.steps
                        for item in step.resources
                    ),
                )
                if resource.artifact_ref
            }
            for resource_ref, resource in recipe_resources.items():
                source_path = (
                    str(Path(source_root) / resource_ref) if source_root else ""
                )
                copied = self._copy_existing_artifact_record(
                    resource_ref,
                    source_root=source_root,
                    source_path=source_path,
                    write_report=write_report,
                    report_kind="execution_recipe_resource",
                    report_role="recipe_resource",
                )
                if copied is None:
                    raise RuntimeError(
                        f"execution recipe resource is unavailable: {resource_ref}"
                    )
                expected_hash = str(resource.content_hash).removeprefix("sha256:")
                if (
                    expected_hash
                    and copied.content_sha256.removeprefix("sha256:") != expected_hash
                ):
                    raise RuntimeError(
                        f"execution recipe resource hash mismatch: {resource_ref}"
                    )
        declared_status = str(
            cv_metadata.get("reproducibility_status")
            or config_snapshot.get("reproducibility_status")
            or ""
        ).strip()
        if declared_status:
            config_snapshot["reproducibility_status"] = declared_status

        from screen_selector.cv.result_store.recipe_persistence import (
            prepare_config_snapshot_for_persistence,
            write_verified_recipe_artifact,
        )

        prepared_snapshot = prepare_config_snapshot_for_persistence(
            config_snapshot,
            legacy_reason="imported CV entry has no immutable execution recipe",
        )
        config_snapshot = prepared_snapshot.to_dict()
        execution_recipe_ref = ""
        prepared_snapshot, recipe_record = write_verified_recipe_artifact(
            self.context.artifact_store,
            layout.execution_recipe_ref,
            config_snapshot,
            producer="data_manager",
        )
        config_snapshot = prepared_snapshot.to_dict()
        if recipe_record is not None:
            execution_recipe_ref = layout.execution_recipe_ref
            write_report.add_artifact(
                "execution_recipe",
                recipe_record,
                path=str(
                    self.context.artifact_store.resolve_ref(execution_recipe_ref)
                ),
                role="execution_recipe",
            )

        try:
            from screen_selector.cv.result_store.recipe_persistence import (
                write_verified_config_snapshot,
            )

            prepared_snapshot, config_record = write_verified_config_snapshot(
                self.context.artifact_store,
                layout.config_snapshot_ref,
                config_snapshot,
                producer="data_manager",
            )
            config_snapshot = prepared_snapshot.to_dict()
            write_report.add_artifact(
                "config_snapshot",
                config_record,
                path=str(
                    self.context.artifact_store.resolve_ref(layout.config_snapshot_ref)
                ),
                role="config",
            )
        except Exception as exc:
            write_report.warn("config_snapshot_write_failed", error=str(exc))
            if execution_recipe_ref:
                raise RuntimeError(
                    "reproducible CV import requires a persisted config snapshot"
                ) from exc
        try:
            metrics_record = self.context.artifact_store.write_json(
                layout.metrics_ref,
                metrics_payload,
                producer="data_manager",
            )
            write_report.add_artifact(
                "metrics",
                metrics_record,
                path=str(self.context.artifact_store.resolve_ref(layout.metrics_ref)),
                role="metrics",
            )
        except Exception as exc:
            write_report.warn("metrics_write_failed", error=str(exc))

        standard_output_map = dict(metadata_view.standard_outputs or {})

        copied_standard_refs = {"mask": "", "grayscale": "", "cutout": ""}
        output_assets: List[ArtifactEnvelope] = []
        for kind_name, target_ref in (
            ("mask", layout.mask_ref),
            ("grayscale", layout.grayscale_ref),
            ("cutout", layout.cutout_ref),
        ):
            item = standard_output_map.get(kind_name) or {}
            raw_artifact_ref = str(
                item.get("artifact_ref") or item.get("ref") or ""
            ).strip()
            source_path = str(item.get("path") or "").strip()
            if not source_path and source_root and raw_artifact_ref:
                source_path = str(Path(source_root) / raw_artifact_ref)
            copied_record = self._copy_existing_artifact_record(
                target_ref,
                source_root=source_root,
                source_path=source_path,
                media_type=str(item.get("mime") or "image/png"),
                write_report=write_report if item else None,
                report_kind=kind_name,
                report_role="standard_output",
            )
            if copied_record is not None:
                copied_standard_refs[kind_name] = copied_record.artifact_ref
                output_assets.append(
                    self._asset_envelope_from_copied_record(
                        copied_record,
                        kind=kind_name,
                        role="standard_output",
                        source_image_artifact_ref=source_image_ref,
                        original_asset=item,
                        source_root=source_root,
                        write_report=write_report,
                    )
                )

        extra_output_records: List[ExtraOutputRecord] = []
        copied_extra_refs: Dict[str, str] = {}
        for item in list(metadata_view.extra_outputs or []):
            extra_record = self._copy_extra_output_record(
                layout,
                item,
                source_root=source_root,
                source_image_artifact_ref=source_image_ref,
                output_assets=output_assets,
                write_report=write_report,
            )
            if extra_record is not None:
                copied_extra_refs[extra_record.kind] = extra_record.artifact_ref
                extra_output_records.append(extra_record)

        primary_target_ref = {
            "mask": layout.mask_ref,
            "grayscale": layout.grayscale_ref,
            "cutout": layout.cutout_ref,
        }.get(primary_output_kind, "")
        if not primary_target_ref and primary_output_kind:
            primary_ext = Path(original_image_path or "primary.png").suffix.lstrip(".")
            primary_target_ref = layout.extra_output_ref(
                primary_output_kind,
                file_ext=primary_ext or "png",
            )

        primary_source_path = metadata_view.primary_output_path or original_image_path
        primary_source_label = (
            "primary_output_path"
            if metadata_view.primary_output_path
            else "primary_image_path"
        )
        if (
            primary_target_ref
            and not copied_standard_refs.get(primary_output_kind)
            and not copied_extra_refs.get(primary_output_kind)
            and primary_source_path
            and Path(primary_source_path).exists()
        ):
            try:
                record = self._copy_existing_artifact_record(
                    primary_target_ref,
                    source_path=primary_source_path,
                    write_report=write_report,
                    report_kind=primary_output_kind,
                    report_role=(
                        "standard_output"
                        if primary_output_kind in {"mask", "grayscale", "cutout"}
                        else "extra_output"
                    ),
                )
                if record is not None:
                    output_assets.append(
                        self._asset_envelope_from_copied_record(
                            record,
                            kind=primary_output_kind,
                            role=(
                                "standard_output"
                                if primary_output_kind
                                in {"mask", "grayscale", "cutout"}
                                else "extra_output"
                            ),
                            source_image_artifact_ref=source_image_ref,
                            metadata={
                                "derived_from": primary_source_label,
                            },
                        )
                    )
                    if primary_output_kind in {"mask", "grayscale", "cutout"}:
                        copied_standard_refs[primary_output_kind] = record.artifact_ref
                    else:
                        copied_extra_refs[primary_output_kind] = record.artifact_ref
                        extra_output_records.append(
                            ExtraOutputRecord(
                                kind=primary_output_kind,
                                artifact_ref=record.artifact_ref,
                                metadata={"derived_from": primary_source_label},
                            )
                        )
            except Exception as exc:
                write_report.warn(
                    "primary_output_copy_failed",
                    kind=primary_output_kind,
                    artifact_ref=primary_target_ref,
                    source_path=primary_source_path,
                    error=str(exc),
                )

        primary_artifact_ref = (
            copied_standard_refs.get(primary_output_kind, "")
            or copied_extra_refs.get(primary_output_kind, "")
        )
        structured_primary = (
            str(cv_metadata.get("primary_output_source") or "").strip().lower()
            == "structured_result"
        )
        if not primary_artifact_ref and not structured_primary:
            for candidate in ("cutout", "grayscale", "mask"):
                if copied_standard_refs.get(candidate):
                    primary_output_kind = candidate
                    primary_artifact_ref = copied_standard_refs[candidate]
                    break
        if not primary_artifact_ref and not structured_primary:
            for entry in extra_output_records:
                if (
                    entry.artifact_ref
                    and str(entry.role or "").strip().lower()
                    != "structured_result"
                ):
                    primary_output_kind = str(entry.kind or primary_output_kind or "")
                    primary_artifact_ref = entry.artifact_ref
                    break
        if not primary_artifact_ref and not structured_primary:
            write_report.warn(
                "primary_output_missing",
                kind=primary_output_kind,
                original_image_path=original_image_path,
            )
        resolved_primary_output_kind = (
            primary_output_kind
            if primary_artifact_ref or structured_primary
            else ""
        )

        structured_assets_by_kind = {
            str(asset.kind or ""): asset
            for asset in output_assets
            if str(asset.role or "") == "structured_result"
            and str(asset.kind or "")
            and str(asset.artifact_ref or "")
        }
        structured_results: List[Dict[str, Any]] = []
        for raw_result in list(cv_metadata.get("structured_results") or []):
            if not isinstance(raw_result, dict):
                continue
            result = dict(raw_result)
            storage = str(result.get("storage") or "").strip().lower()
            if storage == "inline" or (
                "value" in result
                and not (result.get("artifact_ref") or result.get("ref"))
            ):
                structured_results.append(result)
                continue
            asset = structured_assets_by_kind.get(
                str(result.get("kind") or "").strip()
            )
            if asset is None:
                continue
            result["storage"] = "artifact"
            result["ref"] = asset.artifact_ref
            result["artifact_ref"] = asset.artifact_ref
            if asset.mime:
                result["mime"] = asset.mime
            structured_results.append(result)

        if selection_id not in self.context.selection_ids:
            self.context.manifest.selections.append(
                SourceSelection(
                    selection_id=selection_id,
                    source_kind=source_kind,
                    element_id=element_id,
                    region_id=region_id,
                    bbox=self._element_bbox_payload(element_obj),
                    source_image_artifact_ref=source_image_ref,
                    metadata={
                        "entry_index": int(entry_index),
                        "annotation": str(series_entry_data.get("annotation", "") or ""),
                    },
                )
            )
            self.context.selection_ids.add(selection_id)

        if run_id not in self.context.run_ids:
            self.context.manifest.cv_runs.append(
                CvRunRecord(
                    run_id=run_id,
                    selection_id=selection_id,
                    run_kind=run_kind,
                    method_key=method_key,
                    runtime=runtime_name,
                    config_snapshot_ref=layout.config_snapshot_ref,
                    execution_recipe_ref=execution_recipe_ref,
                    metrics_ref=layout.metrics_ref,
                    outputs=CvRunOutputs(
                        assets=output_assets,
                        primary_output_kind=resolved_primary_output_kind,
                    ),
                    created_at=str(
                        series_entry_data.get("timestamp")
                        or getattr(series_entry_obj, "timestamp", "")
                        or datetime.datetime.now().isoformat()
                    ),
                    producer_version="Screph_v_dev",
                    status="saved",
                    human_note=str(
                        cv_metadata.get("human_note")
                        or cv_metadata.get("run_human_note")
                        or ""
                    ),
                    metadata={
                        "element_id": element_id,
                        **source_assets,
                        "annotation_summary": str(
                            cv_metadata.get("annotation_summary")
                            or series_entry_data.get("annotation", "")
                            or ""
                        ),
                        "series_kind": str(cv_metadata.get("series_kind") or ""),
                        "selected_output_modes": list(
                            metadata_view.selected_output_modes
                        ),
                        "declared_output_kinds": list(
                            cv_metadata.get("declared_output_kinds") or []
                        ),
                        "primary_output_source": str(
                            cv_metadata.get("primary_output_source") or ""
                        ),
                        "primary_output_role": str(
                            cv_metadata.get("primary_output_role") or ""
                        ),
                        "output_mode_resolution": str(
                            cv_metadata.get("output_mode_resolution") or ""
                        ),
                        "structured_results": structured_results,
                        "write_report": write_report.to_dict(),
                        "source_write_report": source_write_report,
                        "execution_recipe_hash": str(
                            config_snapshot.get("execution_recipe_hash") or ""
                        ),
                        "recipe_hash": str(
                            config_snapshot.get("execution_recipe_hash") or ""
                        ),
                        "reproducibility_status": str(
                            config_snapshot.get("reproducibility_status")
                            or "lineage_unknown"
                        ),
                        "root_recipe_node_id": str(
                            config_snapshot.get("root_recipe_node_id") or ""
                        ),
                        "root_recipe_outcome": {
                            "root_node_id": str(
                                config_snapshot.get("root_recipe_node_id") or ""
                            ),
                            "assets": [
                                {
                                    "kind": asset.kind,
                                    "artifact_ref": asset.artifact_ref,
                                    "sha256": asset.sha256,
                                    "size_px": dict(asset.size_px or {}),
                                }
                                for asset in output_assets
                            ],
                        },
                    },
                )
            )
            self.context.run_ids.add(run_id)

        return self._project_entry(
            series_entry_data,
            run_id=run_id,
            region_id=region_id,
            primary_artifact_ref=primary_artifact_ref,
            output_kind=resolved_primary_output_kind,
            config_snapshot_ref=layout.config_snapshot_ref,
            write_report=write_report,
        )

    def _project_entry(
        self,
        series_entry_data: Dict[str, Any],
        *,
        run_id: str,
        region_id: str,
        primary_artifact_ref: str,
        output_kind: str,
        config_snapshot_ref: str,
        write_report: WriteReport,
    ) -> Dict[str, Any]:
        """Point the series entry and its region at the run in the new manifest."""
        artifact_dir_name = self.context.artifact_dir_name
        if primary_artifact_ref:
            series_entry_data["image_path"] = self._project_artifact_rel_path(
                artifact_dir_name,
                primary_artifact_ref,
            )
        else:
            series_entry_data.pop("image_path", None)
        series_entry_data["cv_run_id"] = run_id
        if output_kind:
            series_entry_data["output_kind"] = output_kind
        else:
            series_entry_data.pop("output_kind", None)
        if config_snapshot_ref:
            series_entry_data["cv_metadata_path"] = self._project_artifact_rel_path(
                artifact_dir_name,
                config_snapshot_ref,
            )
        series_entry_data.pop("cv_metadata", None)
        series_entry_data["write_report"] = write_report.to_dict()

        if region_id:
            region_payload = {
                "annotation": series_entry_data.get("annotation", ""),
                "kind": "cv_result",
                "cv_run_id": run_id,
                "cv_metadata_path": series_entry_data.get("cv_metadata_path", ""),
            }
            if series_entry_data.get("image_path"):
                region_payload["image_path"] = series_entry_data["image_path"]
            if output_kind:
                region_payload["output_kind"] = output_kind
            self.context.regions_dict[region_id] = region_payload

        return series_entry_data
