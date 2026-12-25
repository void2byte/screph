"""Selector-owned contribution to a complete frozen Screph project."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
import stat

from project_core import (
    ProjectModuleSnapshotContribution,
    ProjectSnapshotContext,
    require_portable_artifact_root,
    resolve_artifact_ref,
    validate_artifact_ref,
)
from screen_selector.capture.domain.project_timeline_state import (
    project_timeline_state_path,
)
from screen_selector.selector.application.frame_bound_image_series_index_service import (
    frame_bound_image_series_index_path,
)
from screen_selector.selector.application.temporal_markup_service import (
    read_temporal_markup_project_payload,
    temporal_markup_path,
)

from .project_package_reader import ProjectPackageReader
from .project_location import MAX_PROJECT_JSON_BYTES, read_project_document, safe_project_path

SELECTOR_MARKUP_SNAPSHOT_FORMAT = "screph.selector-markup-snapshot.v1"


class SelectorSnapshotError(RuntimeError):
    pass


def freeze_selector_markup(
    project_file_path: str | Path,
    context: ProjectSnapshotContext,
    *,
    checkpoint: Callable[[], None] | None = None,
) -> ProjectModuleSnapshotContribution:
    """Capture the saved Selector package without importing Learning state."""

    if not isinstance(context, ProjectSnapshotContext):
        raise TypeError("context must be ProjectSnapshotContext")
    checkpoint = checkpoint or (lambda: None)
    source_project = safe_project_path(project_file_path).resolve(strict=True)
    if not source_project.is_file() or source_project.is_symlink():
        raise SelectorSnapshotError("Selector project must be a regular saved file")
    read_result = ProjectPackageReader().read(str(source_project))
    if not read_result.ok:
        detail = read_result.error_detail or read_result.error
        raise SelectorSnapshotError(
            f"Selector project cannot be frozen: {detail or 'invalid package'}"
        )
    source_project = safe_project_path(read_result.canonical_project_path).resolve(strict=True)
    project_info = read_result.payload.get("project_info")
    source_project_id = (
        str(project_info.get("project_id") or "").strip()
        if isinstance(project_info, dict)
        else ""
    )
    if source_project_id != context.project_id:
        raise SelectorSnapshotError(
            "Selector project identity changed before snapshot composition"
        )
    read_temporal_markup_project_payload(read_result.payload, source_project)

    artifact_root_ref = require_portable_artifact_root(read_result.artifact_root_rel)
    source_artifact_root = resolve_artifact_ref(
        source_project.parent,
        artifact_root_ref,
        require_exists=True,
    )
    if not source_artifact_root.is_dir():
        raise SelectorSnapshotError("Selector artifact_root is not a directory")
    inventory_before = _source_inventory(source_artifact_root)

    checkpoint()
    source_project_digest = f"sha256:{read_result.canonical_content_sha256}"
    project_record = context.artifacts.write_file(
        "snapshot/selector/project.json",
        source_project,
        expected_source_digest=source_project_digest,
        max_bytes=MAX_PROJECT_JSON_BYTES,
        media_type="application/json",
        file_ext="json",
        producer="screen_selector.frozen_snapshot",
    )

    copied_files: list[dict[str, object]] = []
    total_bytes = 0
    for relative, source_path, _identity in inventory_before:
        checkpoint()
        destination_ref = f"snapshot/selector/artifacts/{relative}"
        record = context.artifacts.write_file(
            destination_ref,
            source_path,
            media_type=_media_type(source_path),
            file_ext=_file_ext(source_path),
            producer="screen_selector.frozen_snapshot",
        )
        total_bytes += record.size_bytes
        copied_files.append(
            {
                "source_ref": f"{artifact_root_ref}/{relative}",
                "snapshot_ref": record.artifact_ref,
                "content_sha256": record.content_sha256,
                "size_bytes": record.size_bytes,
            }
        )

    sidecars: list[dict[str, object]] = []
    for role, sidecar_path, destination_name in (
        ("temporal_markup", temporal_markup_path(source_project), "temporal-markup.json"),
        ("timeline_state", project_timeline_state_path(source_project), "timeline-state.json"),
        (
            "frame_bound_image_series",
            frame_bound_image_series_index_path(source_project),
            "frame-bound-image-series.json",
        ),
    ):
        if not sidecar_path.exists():
            continue
        checkpoint()
        _require_regular_file(sidecar_path)
        record = context.artifacts.write_file(
            f"snapshot/selector/sidecars/{destination_name}",
            sidecar_path.resolve(strict=True),
            media_type="application/json",
            file_ext="json",
            producer="screen_selector.frozen_snapshot",
        )
        if role == "temporal_markup":
            temporal_ref = read_result.payload.get("temporal_markup")
            expected_hash = (
                str(temporal_ref.get("content_hash") or "").strip()
                if isinstance(temporal_ref, dict)
                and temporal_ref.get("state") == "present"
                else ""
            )
            if expected_hash and record.content_sha256 != f"sha256:{expected_hash}":
                raise SelectorSnapshotError(
                    "Temporal markup changed after project validation"
                )
        sidecars.append(
            {
                "role": role,
                "snapshot_ref": record.artifact_ref,
                "content_sha256": record.content_sha256,
                "size_bytes": record.size_bytes,
            }
        )

    checkpoint()
    if _source_inventory(source_artifact_root) != inventory_before:
        raise SelectorSnapshotError(
            "Selector artifact membership changed while the snapshot was captured"
        )
    if f"sha256:{read_project_document(source_project)[1]}" != source_project_digest:
        raise SelectorSnapshotError(
            "Selector project changed while the snapshot was captured"
        )

    observed_at = _utc_now()
    catalog = context.artifacts.write_json(
        "snapshot/selector/markup.json",
        {
            "format": SELECTOR_MARKUP_SNAPSHOT_FORMAT,
            "project_id": context.project_id,
            "source_schema_version": read_result.payload.get("schema_version"),
            "source_artifact_root": artifact_root_ref,
            "project_ref": project_record.artifact_ref,
            "project_digest": project_record.content_sha256,
            "project_size_bytes": project_record.size_bytes,
            "files": copied_files,
            "sidecars": sidecars,
            "observed_at": observed_at,
        },
        producer="screen_selector.frozen_snapshot",
    )
    return ProjectModuleSnapshotContribution(
        module_id="selector.markup",
        module_contract_version="1.0.0",
        owner_id="screen_selector",
        artifact_ref=catalog.artifact_ref,
        content_sha256=catalog.content_sha256,
        materiality="material",
        observed_at=observed_at,
        observed_generation={
            "source_project_digest": source_project_digest,
            "artifact_file_count": len(copied_files),
        },
        summary={
            "artifact_file_count": len(copied_files),
            "sidecar_count": len(sidecars),
            "artifact_size_bytes": total_bytes,
        },
    )


def _source_inventory(
    root: Path,
) -> tuple[tuple[str, Path, tuple[int, int, int, int]], ...]:
    records: list[tuple[str, Path, tuple[int, int, int, int]]] = []
    for path in sorted(root.rglob("*"), key=lambda item: item.as_posix().casefold()):
        if path.is_symlink() or (
            getattr(path, "is_junction", None) is not None and path.is_junction()
        ):
            raise SelectorSnapshotError(
                f"Selector artifact tree contains a link-like path: {path}"
            )
        if path.is_dir():
            continue
        _require_regular_file(path)
        file_stat = path.stat(follow_symlinks=False)
        relative = path.relative_to(root).as_posix()
        validate_artifact_ref(relative)
        records.append(
            (
                relative,
                path.resolve(strict=True),
                (
                    int(file_stat.st_dev),
                    int(file_stat.st_ino),
                    int(file_stat.st_size),
                    int(file_stat.st_mtime_ns),
                ),
            )
        )
    return tuple(records)


def _require_regular_file(path: Path) -> None:
    if path.is_symlink() or not stat.S_ISREG(path.stat(follow_symlinks=False).st_mode):
        raise SelectorSnapshotError(f"Expected a regular Selector file: {path}")


def _media_type(path: Path) -> str:
    return {
        ".json": "application/json",
        ".jsonl": "application/x-ndjson",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
    }.get(path.suffix.lower(), "application/octet-stream")


def _file_ext(path: Path) -> str:
    suffix = path.suffix.removeprefix(".").lower()
    return suffix if len(suffix) <= 16 and suffix.isalnum() else ""


def _utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


__all__ = [
    "SELECTOR_MARKUP_SNAPSHOT_FORMAT",
    "SelectorSnapshotError",
    "freeze_selector_markup",
]
