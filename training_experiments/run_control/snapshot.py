"""Consistent portable snapshots of an active or terminal image-training run."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
import errno
import hashlib
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import time

from project_core import (
    ArtifactStore,
    MAX_CANONICAL_JSON_BYTES,
    canonical_json_bytes,
    parse_canonical_json_bytes,
    sha256_bytes,
    validate_artifact_ref,
    validate_sha256_digest,
)
from training_experiments.contracts import require_valid_run_command

from .store import RunControlSnapshot, RunControlStore, RunControlStoreError
from .schema import configure_run_control_durability

TRAINING_RUN_SNAPSHOT_FORMAT = "screph.image-training-run-snapshot.v3"


@dataclass(frozen=True, slots=True)
class RunSnapshotArtifact:
    artifact_ref: str
    content_sha256: str
    size_bytes: int


@dataclass(frozen=True, slots=True)
class TrainingRunSnapshotBundle:
    directory: str
    database_path: str
    manifest_path: str
    database_digest: str
    snapshot: RunControlSnapshot
    artifacts: tuple[RunSnapshotArtifact, ...]


@dataclass(frozen=True, slots=True)
class CapturedRunControlSnapshot:
    database_path: str
    database_digest: str
    database_size_bytes: int
    snapshot: RunControlSnapshot
    events: tuple[dict[str, object], ...]


def export_training_run_snapshot(
    control_database_path: str | Path,
    destination_directory: str | Path,
    *,
    artifact_root: str | Path | None = None,
) -> TrainingRunSnapshotBundle:
    """Publish a standalone online-backup and its digest-addressed artifact closure."""

    source_path = Path(control_database_path).expanduser().resolve(strict=True)
    if not source_path.is_file():
        raise FileNotFoundError(str(source_path))
    destination = Path(destination_directory).expanduser().resolve(strict=False)
    parent = destination.parent.resolve(strict=True)
    if destination.exists():
        raise FileExistsError(str(destination))

    temporary = Path(
        tempfile.mkdtemp(prefix=f".{destination.name}-", dir=str(parent))
    ).resolve(strict=True)
    try:
        database_path = temporary / "control.snapshot.sqlite3"
        captured = capture_run_control_snapshot(source_path, database_path)
        observed = captured.snapshot
        events = captured.events
        snapshot_artifacts: tuple[RunSnapshotArtifact, ...] = ()
        if artifact_root is not None:
            artifacts = ArtifactStore(
                Path(artifact_root).expanduser().resolve(strict=True)
            )
            snapshot_artifacts = _export_artifact_closure(
                artifacts,
                temporary / "artifacts",
                snapshot=observed,
                events=events,
            )

        database_digest = captured.database_digest
        manifest_path = temporary / "snapshot-manifest.json"
        manifest_path.write_bytes(
            canonical_json_bytes(
                {
                    "format": TRAINING_RUN_SNAPSHOT_FORMAT,
                    "created_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
                    "run_id": observed.run_id,
                    "run_state": observed.run_state.value,
                    "run_revision": observed.run_revision,
                    "run_updated_at": observed.run_updated_at,
                    "attempt_id": observed.attempt_id,
                    "attempt_number": observed.attempt_number,
                    "attempt_state": observed.attempt_state.value,
                    "attempt_revision": observed.attempt_revision,
                    "execution_revision": observed.execution.revision,
                    "lease_revision": observed.lease_revision,
                    "spec_ref": observed.spec_ref,
                    "spec_digest": observed.spec_digest,
                    "last_event_sequence": observed.last_event_sequence,
                    "last_command_sequence": observed.last_command_sequence,
                    "database": {
                        "filename": database_path.name,
                        "content_sha256": database_digest,
                        "size_bytes": database_path.stat().st_size,
                    },
                    "artifacts": [
                        {
                            "artifact_ref": item.artifact_ref,
                            "content_sha256": item.content_sha256,
                            "size_bytes": item.size_bytes,
                            "snapshot_path": f"artifacts/{item.artifact_ref}",
                        }
                        for item in snapshot_artifacts
                    ],
                }
            )
        )
        _publish_snapshot_directory(temporary, destination)
    except BaseException:
        _remove_temporary_directory(temporary, parent)
        raise

    return TrainingRunSnapshotBundle(
        directory=str(destination),
        database_path=str(destination / database_path.name),
        manifest_path=str(destination / manifest_path.name),
        database_digest=database_digest,
        snapshot=observed,
        artifacts=snapshot_artifacts,
    )


def capture_run_control_snapshot(
    control_database_path: str | Path,
    destination_database_path: str | Path,
) -> CapturedRunControlSnapshot:
    """Create and validate one standalone SQLite cut without copying artifacts."""

    source_path = Path(control_database_path).expanduser().resolve(strict=True)
    if not source_path.is_file():
        raise FileNotFoundError(str(source_path))
    destination_path = Path(destination_database_path).expanduser().resolve(
        strict=False
    )
    destination_path.parent.resolve(strict=True)
    if destination_path.exists():
        raise FileExistsError(str(destination_path))

    source_snapshot = RunControlStore.open(source_path).snapshot()
    _online_backup(source_path, destination_path)
    integrity = sqlite3.connect(str(destination_path), timeout=5.0)
    try:
        configure_run_control_durability(integrity)
        quick_check = tuple(
            str(row[0]) for row in integrity.execute("PRAGMA quick_check").fetchall()
        )
    finally:
        integrity.close()
    if quick_check != ("ok",):
        raise RunControlStoreError(
            "Run-control backup failed SQLite quick_check: "
            + ", ".join(quick_check)
        )

    snapshot_store = RunControlStore.open(destination_path)
    observed = snapshot_store.snapshot()
    if observed.run_id != source_snapshot.run_id:
        raise RunControlStoreError("Run-control backup changed run identity")
    events = snapshot_store.events_since()
    if tuple(int(event["sequence"]) for event in events) != tuple(
        range(1, observed.last_event_sequence + 1)
    ):
        raise RunControlStoreError("Run-control backup has a broken event sequence")
    _validate_command_rows(destination_path, observed)
    database_digest = _sha256_file(destination_path)
    return CapturedRunControlSnapshot(
        database_path=str(destination_path.resolve(strict=True)),
        database_digest=database_digest,
        database_size_bytes=destination_path.stat().st_size,
        snapshot=observed,
        events=events,
    )


def _export_artifact_closure(
    artifacts: ArtifactStore,
    destination_root: Path,
    *,
    snapshot: RunControlSnapshot,
    events: tuple[dict[str, object], ...],
) -> tuple[RunSnapshotArtifact, ...]:
    expected: dict[str, str] = {}
    pending: list[str] = []

    def include(artifact_ref: object, content_sha256: object) -> None:
        if artifact_ref is None and content_sha256 is None:
            return
        if type(artifact_ref) is not str or type(content_sha256) is not str:
            raise RunControlStoreError(
                "Snapshot artifact ref and digest must be paired"
            )
        try:
            normalized_ref = validate_artifact_ref(artifact_ref)
            normalized_digest = validate_sha256_digest(content_sha256)
        except (TypeError, ValueError) as error:
            raise RunControlStoreError(
                "Snapshot contains an invalid artifact ref or digest"
            ) from error
        previous = expected.get(normalized_ref)
        if previous is not None and previous != normalized_digest:
            raise RunControlStoreError(
                f"Artifact {normalized_ref!r} has conflicting snapshot digests"
            )
        if previous is None:
            expected[normalized_ref] = normalized_digest
            pending.append(normalized_ref)

    include(snapshot.spec_ref, snapshot.spec_digest)
    include(snapshot.resume_checkpoint_ref, snapshot.resume_checkpoint_digest)
    for event in events:
        for artifact_ref, content_sha256 in _iter_artifact_pairs(event):
            include(artifact_ref, content_sha256)

    exported: list[RunSnapshotArtifact] = []
    cursor = 0
    while cursor < len(pending):
        artifact_ref = pending[cursor]
        cursor += 1
        content_sha256 = expected[artifact_ref]
        snapshot_path, size_bytes = _copy_exact_artifact(
            artifacts,
            destination_root,
            artifact_ref=artifact_ref,
            content_sha256=content_sha256,
        )
        exported.append(
            RunSnapshotArtifact(
                artifact_ref=artifact_ref,
                content_sha256=content_sha256,
                size_bytes=size_bytes,
            )
        )
        for document in _iter_artifact_documents(snapshot_path, artifact_ref):
            for nested_ref, nested_digest in _iter_artifact_pairs(document):
                include(nested_ref, nested_digest)

    return tuple(sorted(exported, key=lambda item: item.artifact_ref))


def _copy_exact_artifact(
    artifacts: ArtifactStore,
    destination_root: Path,
    *,
    artifact_ref: str,
    content_sha256: str,
) -> tuple[Path, int]:
    if artifacts.current_digest(artifact_ref) != content_sha256:
        raise RunControlStoreError(
            f"Snapshot artifact digest changed or is unavailable: {artifact_ref}"
        )
    source_path = artifacts.resolve_ref(artifact_ref)
    destination_path = destination_root.joinpath(*artifact_ref.split("/"))
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    size_bytes = 0
    with source_path.open("rb") as source, destination_path.open("xb") as target:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            target.write(chunk)
            digest.update(chunk)
            size_bytes += len(chunk)
        target.flush()
        os.fsync(target.fileno())
    copied_digest = f"sha256:{digest.hexdigest()}"
    if copied_digest != content_sha256:
        raise RunControlStoreError(
            f"Snapshot artifact changed while it was copied: {artifact_ref}"
        )
    if artifacts.current_digest(artifact_ref) != content_sha256:
        raise RunControlStoreError(
            f"Snapshot artifact changed after it was copied: {artifact_ref}"
        )
    return destination_path, size_bytes


def _iter_artifact_documents(
    snapshot_path: Path,
    artifact_ref: str,
):
    if artifact_ref.endswith(".json"):
        if snapshot_path.stat().st_size > MAX_CANONICAL_JSON_BYTES:
            raise RunControlStoreError(
                f"Snapshot JSON artifact exceeds the canonical limit: {artifact_ref}"
            )
        yield parse_canonical_json_bytes(snapshot_path.read_bytes())
        return
    if not artifact_ref.endswith(".jsonl"):
        return
    with snapshot_path.open("rb") as stream:
        for line_number, line in enumerate(stream, start=1):
            if not line.endswith(b"\n") or line == b"\n":
                raise RunControlStoreError(
                    f"Snapshot JSONL artifact has an invalid row {line_number}: "
                    f"{artifact_ref}"
                )
            yield parse_canonical_json_bytes(line[:-1])


def _iter_artifact_pairs(value: object):
    if isinstance(value, dict):
        direct_pairs = (
            (value.get("artifact_ref"), value.get("content_sha256")),
            (value.get("evidence_ref"), value.get("evidence_sha256")),
            (
                value.get("runtime_profile_artifact_ref"),
                value.get("runtime_profile_digest"),
            ),
        )
        for artifact_ref, content_sha256 in direct_pairs:
            if artifact_ref is not None or content_sha256 is not None:
                yield artifact_ref, content_sha256
        for field, artifact_ref in value.items():
            if not field.endswith("_ref") or field in {
                "artifact_ref",
                "evidence_ref",
                "runtime_profile_ref",
                "runtime_profile_artifact_ref",
            }:
                continue
            stem = field[:-4]
            content_sha256 = value.get(f"{stem}_digest")
            if content_sha256 is not None:
                yield artifact_ref, content_sha256
        for nested in value.values():
            yield from _iter_artifact_pairs(nested)
    elif isinstance(value, list):
        for nested in value:
            yield from _iter_artifact_pairs(nested)


def _online_backup(source_path: Path, destination_path: Path) -> None:
    source = sqlite3.connect(str(source_path), timeout=5.0)
    destination = None
    try:
        configure_run_control_durability(source)
        destination = sqlite3.connect(str(destination_path), timeout=5.0)
        configure_run_control_durability(destination)
        source.execute("PRAGMA query_only = ON")
        source.execute("PRAGMA busy_timeout = 5000")
        source.backup(destination)
        destination.commit()
    finally:
        if destination is not None:
            destination.close()
        source.close()


def _validate_command_rows(
    database_path: Path,
    snapshot: RunControlSnapshot,
) -> None:
    connection = sqlite3.connect(str(database_path), timeout=5.0)
    try:
        configure_run_control_durability(connection)
        rows = connection.execute(
            "SELECT sequence, canonical_payload, payload_sha256 "
            "FROM commands WHERE run_id = ? ORDER BY sequence",
            (snapshot.run_id,),
        ).fetchall()
    finally:
        connection.close()
    if tuple(int(row[0]) for row in rows) != tuple(
        range(1, snapshot.last_command_sequence + 1)
    ):
        raise RunControlStoreError("Run-control backup has a broken command sequence")
    for _sequence, payload, digest in rows:
        encoded = bytes(payload)
        if sha256_bytes(encoded) != str(digest):
            raise RunControlStoreError("Run-control backup command digest changed")
        document = parse_canonical_json_bytes(encoded)
        if not isinstance(document, dict):
            raise RunControlStoreError("Run-control backup command is not an object")
        require_valid_run_command(document)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return f"sha256:{digest.hexdigest()}"


def _remove_temporary_directory(path: Path, expected_parent: Path) -> None:
    resolved = path.resolve(strict=False)
    if resolved.parent != expected_parent or not resolved.name.startswith("."):
        raise RuntimeError("Refusing to remove an unexpected snapshot path")
    if resolved.exists():
        shutil.rmtree(resolved)


def _publish_snapshot_directory(source: Path, destination: Path) -> None:
    """Atomically publish after bounded Windows sharing-violation retries."""

    deadline = time.monotonic() + 2.0
    while True:
        try:
            os.replace(source, destination)
            return
        except PermissionError as exc:
            transient_windows_error = os.name == "nt" and (
                getattr(exc, "winerror", None) in {5, 32, 33}
                or exc.errno in {errno.EACCES, errno.EPERM}
            )
            remaining = deadline - time.monotonic()
            if not transient_windows_error or remaining <= 0:
                raise
            time.sleep(min(0.05, remaining))


__all__ = [
    "CapturedRunControlSnapshot",
    "TRAINING_RUN_SNAPSHOT_FORMAT",
    "TrainingRunSnapshotBundle",
    "RunSnapshotArtifact",
    "capture_run_control_snapshot",
    "export_training_run_snapshot",
]
