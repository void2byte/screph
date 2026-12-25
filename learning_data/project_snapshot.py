"""Dataset-owner contribution to a frozen Screph project snapshot."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import sqlite3

from project_core import (
    ArtifactSnapshotCollector,
    ArtifactStore,
    ProjectModuleSnapshotContribution,
    ProjectSnapshotContext,
)

from .classification_store import ClassificationDraftStore
from .contracts import require_valid_dataset_catalog, require_valid_dataset_version
from .dataset_version import utc_now, write_sqlite_draft_snapshot
from .detection_store import DETECTION_TASK_REF, DetectionDraftStore
from .draft_discovery import inspect_dataset_draft
from .image_draft import CLASSIFICATION_TASK_REF
from .source_evidence import parse_source_evidence_link

DATASET_SNAPSHOT_ROOT_FORMAT = "screph.dataset-snapshot-root.v1"
DATASET_SNAPSHOT_HEAD_FORMAT = "screph.dataset-snapshot-draft-head.v1"


class DatasetProjectSnapshotError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class _VersionManifest:
    artifact_ref: str
    content_sha256: str
    payload: dict[str, object]


@dataclass(frozen=True, slots=True)
class _DraftSnapshot:
    dataset_id: str
    title: str
    description: str
    task_ref: str
    revision: int
    sample_count: int
    updated_at: str
    head_ref: str
    head_digest: str


def freeze_dataset_catalog(
    scope_root: str | Path,
    context: ProjectSnapshotContext,
    collector: ArtifactSnapshotCollector,
    *,
    checkpoint: Callable[[], None] | None = None,
) -> ProjectModuleSnapshotContribution:
    """Freeze every draft head/version and its exact source-media closure."""

    if not isinstance(context, ProjectSnapshotContext):
        raise TypeError("context must be ProjectSnapshotContext")
    if not isinstance(collector, ArtifactSnapshotCollector):
        raise TypeError("collector must be ArtifactSnapshotCollector")
    checkpoint = checkpoint or (lambda: None)
    scope = Path(scope_root).expanduser().resolve(strict=True)
    datasets_root = (scope / "datasets").resolve(strict=True)
    source_artifacts = ArtifactStore((scope / "artifacts").resolve(strict=True))

    draft_paths_before = _draft_paths(datasets_root)
    versions_before = _scan_versions(source_artifacts)
    version_inventory_before = tuple(
        (item.artifact_ref, item.content_sha256) for item in versions_before
    )
    versions_by_dataset: dict[str, list[_VersionManifest]] = {}
    for version in versions_before:
        versions_by_dataset.setdefault(str(version.payload["dataset_id"]), []).append(
            version
        )
        collector.include(version.artifact_ref, version.content_sha256)

    drafts: dict[str, _DraftSnapshot] = {}
    for database_path in draft_paths_before:
        checkpoint()
        identity = inspect_dataset_draft(database_path)
        if identity.draft_id in drafts:
            raise DatasetProjectSnapshotError(
                f"Duplicate Learning draft identity: {identity.draft_id}"
            )
        token = _dataset_token(identity.draft_id)
        database_record = write_sqlite_draft_snapshot(
            context.artifacts,
            f"snapshot/datasets/{token}/draft.sqlite3",
            database_path,
            expected_draft_id=identity.draft_id,
            expected_revision=identity.revision,
            producer="learning_data.frozen_snapshot",
        )
        snapshot_path = context.artifacts.resolve_ref(database_record.artifact_ref)
        summary = _validated_summary(snapshot_path, identity.task_ref)
        metadata, media_pairs, source_evidence_pairs = _snapshot_database_metadata(
            snapshot_path
        )
        if (
            str(metadata["draft_id"]) != identity.draft_id
            or int(metadata["revision"]) != identity.revision
        ):
            raise DatasetProjectSnapshotError(
                "Learning draft identity changed during online backup"
            )
        for artifact_ref, content_sha256 in media_pairs:
            collector.include(artifact_ref, content_sha256)
        for artifact_ref, content_sha256 in source_evidence_pairs:
            collector.include(artifact_ref, content_sha256)
        collector.include(
            metadata.get("parent_version_ref"),
            metadata.get("parent_version_digest"),
        )
        collector.include(
            metadata.get("correction_metrics_ref"),
            metadata.get("correction_metrics_digest"),
        )
        observed_at = utc_now()
        head = context.artifacts.write_json(
            f"snapshot/datasets/{token}/draft-head.json",
            {
                "format": DATASET_SNAPSHOT_HEAD_FORMAT,
                "dataset_id": identity.draft_id,
                "description": identity.description,
                "task_ref": identity.task_ref,
                "draft_revision": identity.revision,
                "draft_snapshot_ref": database_record.artifact_ref,
                "draft_snapshot_digest": database_record.content_sha256,
                "sample_count": int(summary.sample_count),
                "parent_version_ref": metadata.get("parent_version_ref"),
                "parent_version_digest": metadata.get("parent_version_digest"),
                "observed_at": observed_at,
            },
            producer="learning_data.frozen_snapshot",
        )
        drafts[identity.draft_id] = _DraftSnapshot(
            dataset_id=identity.draft_id,
            title=identity.name,
            description=identity.description,
            task_ref=identity.task_ref,
            revision=identity.revision,
            sample_count=int(summary.sample_count),
            updated_at=str(metadata["updated_at"]),
            head_ref=head.artifact_ref,
            head_digest=head.content_sha256,
        )

    registrations: list[dict[str, object]] = []
    dataset_ids = sorted(set(drafts).union(versions_by_dataset))
    for dataset_id in dataset_ids:
        checkpoint()
        versions = tuple(
            sorted(
                versions_by_dataset.get(dataset_id, ()),
                key=lambda item: (
                    str(item.payload["created_at"]),
                    item.artifact_ref,
                ),
            )
        )
        latest = versions[-1] if versions else None
        draft = drafts.get(dataset_id)
        state = "active"
        if draft is None:
            if latest is None:
                raise DatasetProjectSnapshotError(
                    f"Dataset {dataset_id} has neither a draft nor a version"
                )
            draft = _archived_draft_snapshot(
                source_artifacts,
                context,
                latest,
            )
            state = "archived"
        for version in versions:
            if str(version.payload["task_ref"]) != draft.task_ref:
                raise DatasetProjectSnapshotError(
                    f"Dataset {dataset_id} mixes incompatible tasks"
                )
        token = _dataset_token(dataset_id)
        root = context.artifacts.write_json(
            f"snapshot/datasets/{token}/root.json",
            {
                "format": DATASET_SNAPSHOT_ROOT_FORMAT,
                "dataset_id": dataset_id,
                "title": draft.title,
                "description": draft.description,
                "task_ref": draft.task_ref,
                "state": state,
                "draft_head_ref": draft.head_ref,
                "draft_head_digest": draft.head_digest,
                "versions": [
                    {
                        "version_id": version.payload["version_id"],
                        "version_ref": version.artifact_ref,
                        "version_digest": version.content_sha256,
                        "created_at": version.payload["created_at"],
                    }
                    for version in versions
                ],
            },
            producer="learning_data.frozen_snapshot",
        )
        registrations.append(
            {
                "dataset_id": dataset_id,
                "title": draft.title,
                "description": draft.description,
                "task_ref": draft.task_ref,
                "state": state,
                "dataset_root_ref": root.artifact_ref,
                "dataset_root_digest": root.content_sha256,
                "draft_head_ref": draft.head_ref,
                "draft_head_digest": draft.head_digest,
                "latest_version_ref": (
                    latest.artifact_ref if latest is not None else None
                ),
                "latest_version_digest": (
                    latest.content_sha256 if latest is not None else None
                ),
                "sample_count": draft.sample_count,
                "updated_at": draft.updated_at,
            }
        )

    if _draft_paths(datasets_root) != draft_paths_before:
        raise DatasetProjectSnapshotError(
            "Dataset membership changed while the project snapshot was captured"
        )
    version_inventory_after = tuple(
        (item.artifact_ref, item.content_sha256)
        for item in _scan_versions(source_artifacts)
    )
    if version_inventory_after != version_inventory_before:
        raise DatasetProjectSnapshotError(
            "Dataset-version membership changed while the snapshot was captured"
        )

    observed_at = utc_now()
    catalog_payload = {
        "$schema": (
            "https://screph.local/schemas/"
            "screph-dataset-catalog-1.0.0.schema.json"
        ),
        "json_role": "dataset_catalog",
        "schema_version": "1.0.0",
        "canonical_profile": "screph.canonical-json.v1",
        "catalog_id": f"dataset-catalog:{context.snapshot_id.split(':', 1)[-1]}",
        "project_id": context.project_id,
        "revision": 1,
        "parent_catalog_ref": None,
        "parent_catalog_digest": None,
        "datasets": registrations,
        "created_at": observed_at,
    }
    require_valid_dataset_catalog(catalog_payload)
    catalog = context.artifacts.write_json(
        "snapshot/datasets/catalog.json",
        catalog_payload,
        producer="learning_data.frozen_snapshot",
    )
    return ProjectModuleSnapshotContribution(
        module_id="datasets.catalog",
        module_contract_version="1.0.0",
        owner_id="learning_data",
        artifact_ref=catalog.artifact_ref,
        content_sha256=catalog.content_sha256,
        materiality="material",
        observed_at=observed_at,
        observed_generation={
            "draft_revisions": [
                {"dataset_id": item.dataset_id, "revision": item.revision}
                for item in sorted(drafts.values(), key=lambda value: value.dataset_id)
            ],
            "version_manifest_count": len(versions_before),
        },
        summary={
            "dataset_count": len(registrations),
            "draft_count": len(drafts),
            "version_count": len(versions_before),
        },
    )


def _scan_versions(artifacts: ArtifactStore) -> tuple[_VersionManifest, ...]:
    root = artifacts.root_dir / "datasets"
    if not root.is_dir():
        return ()
    versions: list[_VersionManifest] = []
    for path in sorted(
        root.glob("*/versions/*/manifest.json"),
        key=lambda item: item.as_posix().casefold(),
    ):
        artifact_ref = path.relative_to(artifacts.root_dir).as_posix()
        content_sha256 = artifacts.current_digest(artifact_ref)
        if content_sha256 is None:
            raise DatasetProjectSnapshotError(
                f"DatasetVersion manifest is unavailable: {artifact_ref}"
            )
        payload = artifacts.load_json(artifact_ref)
        if not isinstance(payload, dict):
            raise DatasetProjectSnapshotError(
                f"DatasetVersion manifest is not an object: {artifact_ref}"
            )
        require_valid_dataset_version(payload)
        versions.append(
            _VersionManifest(
                artifact_ref=artifact_ref,
                content_sha256=content_sha256,
                payload=payload,
            )
        )
    return tuple(versions)


def _draft_paths(root: Path) -> tuple[Path, ...]:
    return tuple(
        path.resolve(strict=True)
        for path in sorted(
            root.glob("*/draft.sqlite3"),
            key=lambda item: item.as_posix().casefold(),
        )
    )


def _validated_summary(path: Path, task_ref: str):
    if task_ref == CLASSIFICATION_TASK_REF:
        with ClassificationDraftStore.open(path) as store:
            return store.summary()
    if task_ref == DETECTION_TASK_REF:
        with DetectionDraftStore.open(path) as store:
            return store.summary()
    raise DatasetProjectSnapshotError(f"Unsupported dataset task: {task_ref}")


def _snapshot_database_metadata(
    path: Path,
) -> tuple[
    dict[str, object],
    tuple[tuple[str, str], ...],
    tuple[tuple[str, str], ...],
]:
    connection = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        draft = connection.execute(
            "SELECT draft_id, task_ref, revision, updated_at, parent_version_ref, "
            "parent_version_digest, correction_metrics_ref, "
            "correction_metrics_digest FROM draft WHERE singleton = 1"
        ).fetchone()
        media = connection.execute(
            "SELECT artifact_ref, content_sha256, source_ref "
            "FROM samples ORDER BY ordinal"
        ).fetchall()
        annotation_sources = (
            connection.execute(
                "SELECT source_ref FROM objects WHERE source_ref IS NOT NULL "
                "ORDER BY ordinal, object_id"
            ).fetchall()
            if draft is not None and draft["task_ref"] == DETECTION_TASK_REF
            else ()
        )
    finally:
        connection.close()
    if draft is None:
        raise DatasetProjectSnapshotError("Draft snapshot metadata is missing")
    source_evidence = []
    # SQLite preserves the annotation links, so their immutable receipt closure
    # must travel with the draft just like source-image import evidence.
    source_refs = tuple(str(row[2]) for row in media) + tuple(
        str(row[0]) for row in annotation_sources
    )
    for source_ref in source_refs:
        link = parse_source_evidence_link(source_ref)
        if link is not None:
            source_evidence.append((link.artifact_ref, link.content_sha256))
    return (
        dict(draft),
        tuple((str(row[0]), str(row[1])) for row in media),
        tuple(dict.fromkeys(source_evidence)),
    )


def _archived_draft_snapshot(
    artifacts: ArtifactStore,
    context: ProjectSnapshotContext,
    latest: _VersionManifest,
) -> _DraftSnapshot:
    payload = latest.payload
    database_ref = str(payload["draft_snapshot_ref"])
    database_digest = str(payload["draft_snapshot_digest"])
    if artifacts.current_digest(database_ref) != database_digest:
        raise DatasetProjectSnapshotError(
            f"Archived dataset draft snapshot changed: {database_ref}"
        )
    summary = _validated_summary(
        artifacts.resolve_ref(database_ref),
        str(payload["task_ref"]),
    )
    metadata, _media_pairs, _source_evidence_pairs = _snapshot_database_metadata(
        artifacts.resolve_ref(database_ref)
    )
    if int(summary.sample_count) != int(payload["sample_count"]):
        raise DatasetProjectSnapshotError(
            "Archived DatasetVersion sample count differs from its draft snapshot"
        )
    dataset_id = str(payload["dataset_id"])
    if str(metadata["draft_id"]) != dataset_id:
        raise DatasetProjectSnapshotError(
            "Archived DatasetVersion points to a different draft identity"
        )
    card_ref = str(payload["dataset_card_ref"])
    card_digest = str(payload["dataset_card_digest"])
    if artifacts.current_digest(card_ref) != card_digest:
        raise DatasetProjectSnapshotError(
            f"Archived dataset card changed: {card_ref}"
        )
    card = json.loads(artifacts.resolve_ref(card_ref).read_text("utf-8"))
    title = str(card.get("name") or "").strip() if isinstance(card, dict) else ""
    if not title:
        raise DatasetProjectSnapshotError("Archived dataset card has no name")
    description = (
        str(card.get("description") or "").strip()
        if isinstance(card, dict)
        else ""
    )
    token = _dataset_token(dataset_id)
    head = context.artifacts.write_json(
        f"snapshot/datasets/{token}/draft-head.json",
        {
            "format": DATASET_SNAPSHOT_HEAD_FORMAT,
            "dataset_id": dataset_id,
            "description": description,
            "task_ref": payload["task_ref"],
            "draft_revision": int(metadata["revision"]),
            "draft_snapshot_ref": database_ref,
            "draft_snapshot_digest": database_digest,
            "sample_count": int(payload["sample_count"]),
            "parent_version_ref": payload.get("parent_version_ref"),
            "parent_version_digest": payload.get("parent_version_digest"),
            "observed_at": utc_now(),
        },
        producer="learning_data.frozen_snapshot",
    )
    return _DraftSnapshot(
        dataset_id=dataset_id,
        title=title,
        description=description,
        task_ref=str(payload["task_ref"]),
        revision=int(metadata["revision"]),
        sample_count=int(summary.sample_count),
        updated_at=str(payload["created_at"]),
        head_ref=head.artifact_ref,
        head_digest=head.content_sha256,
    )


def _dataset_token(dataset_id: str) -> str:
    return hashlib.sha256(dataset_id.encode("utf-8")).hexdigest()[:24]


__all__ = [
    "DATASET_SNAPSHOT_HEAD_FORMAT",
    "DATASET_SNAPSHOT_ROOT_FORMAT",
    "DatasetProjectSnapshotError",
    "freeze_dataset_catalog",
]
