"""Read-only CV manifest enrichment of a detached project load draft."""
from __future__ import annotations

import logging

from screen_selector.selector.domain.models import ImageAnnotationEntry, ScreenElement
from .project_cv_store import (
    CvMetadataView, ManifestIndex, build_cv_metadata_from_manifest_run,
    build_cv_entry_projections_for_element, build_project_artifact_rel_path,
)

logger = logging.getLogger(__name__)

def enrich_entry_from_manifest(
    project_dir: str,
    artifact_root_rel: str,
    manifest_index: ManifestIndex | None,
    entry: "ImageAnnotationEntry",
) -> None:
    run_id = str(getattr(entry, "cv_run_id", "") or "").strip()
    if not run_id or manifest_index is None:
        return
    output_kind = str(getattr(entry, "output_kind", "") or "").strip()
    metadata = build_cv_metadata_from_manifest_run(
        project_dir=project_dir,
        artifact_root_rel=artifact_root_rel,
        manifest_index=manifest_index,
        run_id=run_id,
        fallback_output_kind=output_kind,
    )
    if not metadata:
        return
    try:
        setattr(entry, "cv_metadata", metadata)
    except Exception as exc:
        logger.debug("Could not restore entry cv_metadata from manifest: %s", exc)

    metadata_view = CvMetadataView.from_mapping(
        metadata,
        fallback_output_kind=output_kind,
    )
    if metadata_view.primary_output_path:
        try:
            setattr(entry, "image_path", metadata_view.primary_output_path)
        except Exception as exc:
            logger.debug(
                "Could not restore entry image_path from CV manifest: %s",
                exc,
            )
    if metadata_view.primary_output_kind:
        try:
            setattr(entry, "output_kind", metadata_view.primary_output_kind)
        except Exception as exc:
            logger.debug(
                "Could not restore entry output_kind from CV manifest: %s",
                exc,
            )
    if metadata_view.primary_output_artifact_ref:
        try:
            setattr(
                entry, "artifact_ref", metadata_view.primary_output_artifact_ref
            )
        except Exception as exc:
            logger.debug(
                "Could not restore entry artifact_ref from CV manifest: %s",
                exc,
            )
    assets = [
        dict(item)
        for item in list(metadata.get("assets") or [])
        if isinstance(item, dict)
    ]
    if assets:
        try:
            setattr(entry, "assets", assets)
        except Exception as exc:
            logger.debug(
                "Could not restore entry assets from CV manifest: %s",
                exc,
            )

    if metadata_view.config_snapshot_ref:
        try:
            setattr(
                entry,
                "cv_metadata_path",
                build_project_artifact_rel_path(
                    artifact_root_rel,
                    metadata_view.config_snapshot_ref,
                ),
            )
        except Exception as exc:
            logger.debug(
                "Could not restore entry cv_metadata_path from CV manifest: %s",
                exc,
            )

def merge_manifest_cv_entries(
    *,
    project_dir: str,
    artifact_root_rel: str,
    manifest_index: ManifestIndex | None,
    element_obj: "ScreenElement",
) -> None:
    if manifest_index is None or element_obj is None:
        return
    existing_series = list(getattr(element_obj, "image_series", []) or [])
    existing_run_ids = {
        str(getattr(entry, "cv_run_id", "") or "").strip()
        for entry in existing_series
        if str(getattr(entry, "cv_run_id", "") or "").strip()
    }
    projected_entries = build_cv_entry_projections_for_element(
        project_dir=project_dir,
        artifact_root_rel=artifact_root_rel,
        manifest_index=manifest_index,
        element_id=str(getattr(element_obj, "id", "") or ""),
    )
    for entry in projected_entries:
        run_id = str(getattr(entry, "cv_run_id", "") or "").strip()
        if run_id and run_id in existing_run_ids:
            continue
        existing_series.append(entry)
        if run_id:
            existing_run_ids.add(run_id)
    try:
        existing_series.sort(
            key=lambda item: str(getattr(item, "timestamp", "") or "")
        )
    except Exception:
        pass
    try:
        setattr(element_obj, "image_series", existing_series)
    except Exception:
        pass

