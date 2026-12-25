"""Shared publication primitives for immutable image-dataset versions."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
from typing import Any

from project_core import ArtifactReader, ArtifactRecord, ArtifactStore, canonical_json_bytes, sha256_bytes
from project_core.serialization import MAX_CANONICAL_JSON_BYTES

from .contracts import require_valid_dataset_version

_TRAINING_TRANSFORMS = {
    "classification.single_label.v1": "transform:classification-training-view-v1",
    "detection.axis_aligned_boxes.v1": "transform:detection-training-view-v1",
    "segmentation.instance_masks.v1": "transform:segmentation-training-view-v1",
}

DATASET_VERSION_SCHEMA_URI = (
    "https://screph.local/schemas/screph-dataset-version-1.0.0.schema.json"
)


def utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def write_jsonl(
    artifacts: ArtifactStore,
    artifact_ref: str,
    rows: Iterable[Mapping[str, Any]],
    *,
    checkpoint: Callable[[], None],
    producer: str,
) -> ArtifactRecord:
    with tempfile.TemporaryDirectory(prefix="screph-learning-version-") as temp_dir:
        source = Path(temp_dir) / "payload.jsonl"
        with source.open("wb") as stream:
            for row in rows:
                checkpoint()
                stream.write(canonical_json_bytes(dict(row)))
                stream.write(b"\n")
        return artifacts.write_file(
            artifact_ref,
            source.resolve(strict=True),
            media_type="application/x-ndjson",
            file_ext="jsonl",
            producer=producer,
        )


def load_verified_dataset_version(
    artifacts: ArtifactReader,
    artifact_ref: str,
    expected_digest: str,
    *,
    expected_task_ref: str,
) -> dict[str, object]:
    encoded = artifacts.read_bytes(artifact_ref, max_bytes=MAX_CANONICAL_JSON_BYTES)
    if sha256_bytes(encoded) != expected_digest:
        raise RuntimeError("Parent DatasetVersion digest changed")
    payload = json.loads(encoded)
    if not isinstance(payload, dict):
        raise RuntimeError("Parent DatasetVersion is not an object")
    require_valid_dataset_version(payload)
    if payload["task_ref"] != expected_task_ref:
        raise RuntimeError("Parent DatasetVersion belongs to a different task")
    return payload


@dataclass(frozen=True, slots=True)
class FrozenTrainingView:
    training_view_ref: str
    training_view_digest: str
    split_ref: str
    split_digest: str


def resolve_frozen_training_view(
    artifacts: ArtifactReader,
    dataset_version_ref: str,
    dataset_version_digest: str,
    *,
    expected_task_ref: str,
) -> FrozenTrainingView:
    """Resolve training identity from its DatasetVersion, never parallel inputs.

    Frozen publishers own exact membership and grouped roles. This resolver
    binds their registered materialization and split without inventing another
    mutable membership authority or reading locked-test rows.
    """
    if expected_task_ref not in _TRAINING_TRANSFORMS:
        raise ValueError("Unsupported frozen training task")
    version = load_verified_dataset_version(
        artifacts, dataset_version_ref, dataset_version_digest,
        expected_task_ref=expected_task_ref,
    )
    transform_ref = _TRAINING_TRANSFORMS[expected_task_ref]
    transform = next((item for item in version["materialized_transforms"]
                      if item["transform_ref"] == transform_ref), None)
    if transform is None:
        raise RuntimeError("DatasetVersion has no training materialization for its task")
    result = FrozenTrainingView(
        training_view_ref=str(transform["artifact_ref"]),
        training_view_digest=str(transform["content_sha256"]),
        split_ref=str(version["split_ref"]),
        split_digest=str(version["split_digest"]),
    )
    for artifact_ref, expected_digest in (
        (result.training_view_ref, result.training_view_digest),
        (result.split_ref, result.split_digest),
    ):
        if artifacts.current_digest(artifact_ref) != expected_digest:
            raise RuntimeError(f"DatasetVersion training dependency digest changed: {artifact_ref}")
    return result


def read_verified_jsonl(
    artifacts: ArtifactReader,
    artifact_ref: str,
    expected_digest: str,
) -> tuple[dict[str, object], ...]:
    if artifacts.current_digest(artifact_ref) != expected_digest:
        raise RuntimeError(f"Version dependency digest changed: {artifact_ref}")
    rows: list[dict[str, object]] = []
    digest = hashlib.sha256()
    with artifacts.resolve_ref(artifact_ref).open("rb") as stream:
        for line_number, line in enumerate(stream, start=1):
            digest.update(line)
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict):
                raise RuntimeError(
                    f"Version dependency row {line_number} is not an object"
                )
            rows.append(row)
    if "sha256:" + digest.hexdigest() != expected_digest:
        raise RuntimeError(f"Version dependency digest changed: {artifact_ref}")
    return tuple(rows)


def write_sqlite_draft_snapshot(
    artifacts: ArtifactStore,
    artifact_ref: str,
    database_path: str | Path,
    *,
    expected_draft_id: str,
    expected_revision: int,
    producer: str,
) -> ArtifactRecord:
    source_path = Path(database_path).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="screph-learning-draft-snapshot-") as root:
        snapshot_path = Path(root) / "draft.sqlite3"
        source = sqlite3.connect(
            f"{source_path.as_uri()}?mode=ro",
            uri=True,
            isolation_level=None,
        )
        destination = sqlite3.connect(snapshot_path, isolation_level=None)
        destination.row_factory = sqlite3.Row
        try:
            source.backup(destination)
            destination.execute("PRAGMA journal_mode = DELETE")
            quick_check = tuple(
                str(row[0])
                for row in destination.execute("PRAGMA quick_check").fetchall()
            )
            if quick_check != ("ok",):
                raise RuntimeError(
                    "Draft snapshot failed SQLite quick_check: "
                    + ", ".join(quick_check)
                )
            row = destination.execute(
                "SELECT draft_id, revision FROM draft WHERE singleton = 1"
            ).fetchone()
            if (
                row is None
                or str(row["draft_id"]) != expected_draft_id
                or int(row["revision"]) != expected_revision
            ):
                raise RuntimeError(
                    "Draft changed before its DatasetVersion snapshot was captured"
                )
        finally:
            destination.close()
            source.close()
        return artifacts.write_file(
            artifact_ref,
            snapshot_path.resolve(strict=True),
            media_type="application/vnd.sqlite3",
            file_ext="sqlite3",
            producer=producer,
        )


__all__ = [
    "DATASET_VERSION_SCHEMA_URI",
    "FrozenTrainingView",
    "load_verified_dataset_version",
    "resolve_frozen_training_view",
    "read_verified_jsonl",
    "utc_now",
    "write_sqlite_draft_snapshot",
    "write_jsonl",
]
