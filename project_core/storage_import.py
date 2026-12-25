"""Bulk immutable import: many files of another tree under one pinned topology.

``create_immutable_file`` re-establishes the whole path context for every file:
it pins the coordination and target directory chains, takes the store-wide
topology lock, re-resolves the source path component by component and checks
the root identity before and after each step. For a project Save that copies
hundreds of unchanged materials this per-file setup, and the contention of
parallel writers on the topology lock, cost several times the byte copy.

An import pins each source and target directory chain once, holds the topology
lock for its duration and keeps the per-file guarantees of
``create_immutable_file``: the per-ref lock, no overwrite, case-insensitive
uniqueness of the target name under that lock, a regular non-link source whose
identity is stable while it is read, the expected digest of the copied bytes,
a durable (fsync) staged copy published by link, and a read-back of the file
at its final name that must reproduce that digest; a mismatch rolls the
publication back. (The single-file path reads the staged copy back as well;
the published name is a link to that very file, so the import keeps the
read-back that proves the final location.)
The pinned handles keep the directory chains from being renamed or replaced
while they are held (Windows: opened without delete sharing; POSIX: every
operation is relative to an open directory); they and both roots are
verified once more at the end, and any change fails the import.
"""

from __future__ import annotations

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
import os
from pathlib import Path
import stat
from typing import Any, Callable, Iterable, Mapping
import uuid

from .locking import AdvisoryFileLock
from .paths import (
    ArtifactPathError,
    ArtifactRef,
    ArtifactRefError,
    _is_link_like,
    require_casefold_unique_refs,
    validate_artifact_ref,
)
from .safe_fs import (
    PinnedDirectory,
    PinnedDirectoryCaseCollisionError,
    PinnedDirectoryError,
    PinnedDirectoryNotFoundError,
)
from .validation import validate_sha256_digest

DEFAULT_IMPORT_WORKERS = 8


@dataclass(frozen=True, slots=True)
class ImmutableImport:
    """One file: ``source_ref`` below the source root becomes ``artifact_ref``."""

    artifact_ref: str
    source_ref: str
    expected_digest: str
    media_type: str = "application/octet-stream"
    file_ext: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)


def _real_source_root(source_root: str | os.PathLike[str]) -> Path:
    root = Path(source_root)
    if not root.is_absolute():
        raise ArtifactPathError("import source root must be absolute")
    if not root.is_dir() or _is_link_like(root):
        raise ArtifactPathError("import source root must be an existing real directory")
    resolved = root.resolve(strict=True)
    if _is_link_like(resolved):
        raise ArtifactPathError("import source root cannot be a symlink or junction")
    return resolved


def _digest_pinned_file(directory: PinnedDirectory, name: str) -> tuple[str, int]:
    """Digest one file of a pinned directory; its identity must stay stable."""
    from .storage import AtomicStoreError, _digest_open_file, _file_identity

    descriptor = directory.open_file(name, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    with os.fdopen(descriptor, "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise AtomicStoreError("artifact target is not a regular file")
        digest, size = _digest_open_file(stream)
        after = os.fstat(stream.fileno())
    lexical = directory.stat_child(name)
    if (
        lexical is None
        or not stat.S_ISREG(lexical.st_mode)
        or _file_identity(before) != _file_identity(after)
        or _file_identity(after) != _file_identity(lexical)
    ):
        raise AtomicStoreError("artifact changed identity during read")
    return digest, size


def import_immutable_files(
    store,
    source_root: str | os.PathLike[str],
    items: Iterable[ImmutableImport],
    *,
    producer: str = "",
    workers: int = DEFAULT_IMPORT_WORKERS,
    check_current: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Copy files below ``source_root`` into ``store`` (an ``AtomicFileStore``).

    Returns ``{artifact_ref: ArtifactRecord}``. ``check_current`` runs on the
    calling thread before each file is dispatched and once at the end; its
    exception cancels the files not yet started and propagates unchanged.
    Files already published stay in the store, as with single-file writes:
    the caller owns the transaction (a Save discards its staging store).
    """
    from .storage import (
        ArtifactRecord,
        AtomicStoreError,
        AtomicStoreRootChangedError,
        AtomicStoreSourceChangedError,
        _copy_open_file,
        _file_identity,
        _utc_now,
    )

    if isinstance(workers, bool) or not isinstance(workers, int) or workers < 1:
        raise ValueError("workers must be a positive integer")
    if store._batch is not None:
        raise RuntimeError("A bulk import cannot run inside a pinned store batch")
    normalized = []
    for item in items:
        if not isinstance(item, ImmutableImport):
            raise TypeError("items must be ImmutableImport values")
        validate_sha256_digest(item.expected_digest)
        normalized.append(replace(
            item,
            artifact_ref=validate_artifact_ref(item.artifact_ref),
            source_ref=validate_artifact_ref(item.source_ref),
        ))
    if not normalized:
        return {}
    require_casefold_unique_refs(item.artifact_ref for item in normalized)
    created_at = _utc_now()
    for item in normalized:
        # Reject invalid caller-owned record fields before anything is published.
        ArtifactRecord(
            artifact_ref=item.artifact_ref, content_sha256=item.expected_digest,
            size_bytes=0, media_type=item.media_type, file_ext=item.file_ext,
            created_at=created_at, producer=producer, metadata=item.metadata,
        )
    root = _real_source_root(source_root)

    records: dict[str, Any] = {}
    with ExitStack() as stack:
        try:
            coordination = stack.enter_context(store._coordination_directory())
            stack.enter_context(AdvisoryFileLock(
                coordination.child_path("topology.lock"), timeout_seconds=10.0,
                pinned_parent=coordination,
            ))
            store._assert_root_identity()
            targets: dict[tuple[str, ...], PinnedDirectory] = {}
            for item in normalized:
                parent = ArtifactRef(item.artifact_ref).parts[:-1]
                if parent not in targets:
                    targets[parent] = stack.enter_context(
                        PinnedDirectory(store.root_dir, parent, create=True))
        except PinnedDirectoryCaseCollisionError as exc:
            raise ArtifactRefError(
                "artifact ref collides case-insensitively with stored topology"
            ) from exc
        except PinnedDirectoryError as exc:
            raise AtomicStoreRootChangedError(
                "artifact or coordination directory topology changed"
            ) from exc

        try:
            sources: dict[tuple[str, ...], PinnedDirectory] = {}
            names: dict[tuple[str, ...], dict[str, tuple[str, ...]]] = {}
            for item in normalized:
                parent = ArtifactRef(item.source_ref).parts[:-1]
                if parent not in sources:
                    sources[parent] = stack.enter_context(PinnedDirectory(root, parent))
                    folded: dict[str, tuple[str, ...]] = {}
                    for name in sources[parent].list_names():
                        folded[name.casefold()] = folded.get(name.casefold(), ()) + (name,)
                    names[parent] = folded
        except (PinnedDirectoryCaseCollisionError, PinnedDirectoryNotFoundError) as exc:
            raise ArtifactPathError(
                "import source directory is unavailable or ambiguous"
            ) from exc
        except PinnedDirectoryError as exc:
            raise ArtifactPathError("import source directory is link-like or changed") from exc
        for item in normalized:
            parts = ArtifactRef(item.source_ref).parts
            matches = names[parts[:-1]].get(parts[-1].casefold(), ())
            if matches != (parts[-1],):
                raise ArtifactPathError(
                    f"import source collides case-insensitively: {item.source_ref}"
                    if matches else f"import source is unavailable: {item.source_ref}"
                )

        def import_one(item: ImmutableImport):
            source_parts = ArtifactRef(item.source_ref).parts
            target_parts = ArtifactRef(item.artifact_ref).parts
            source_directory = sources[source_parts[:-1]]
            target_directory = targets[target_parts[:-1]]
            source_name, target_name = source_parts[-1], target_parts[-1]
            with AdvisoryFileLock(
                coordination.child_path(store._lock_name(item.artifact_ref)),
                timeout_seconds=10.0,
                pinned_parent=coordination,
            ):
                store._assert_target_casefold_unique(target_directory, target_name)
                if target_directory.stat_child(target_name) is not None:
                    raise FileExistsError(
                        "immutable artifact already exists: "
                        f"{target_directory.child_path(target_name)}"
                    )
                temporary = f"stage-{uuid.uuid4().hex}"
                try:
                    try:
                        descriptor = source_directory.open_file(
                            source_name, os.O_RDONLY | getattr(os, "O_BINARY", 0))
                    except PinnedDirectoryError as exc:
                        # As resolve_artifact_ref reports a linked source.
                        raise ArtifactPathError(
                            f"import source is link-like or changed: {item.source_ref}"
                        ) from exc
                    with os.fdopen(descriptor, "rb") as source_stream:
                        before = os.fstat(source_stream.fileno())
                        if not stat.S_ISREG(before.st_mode):
                            raise ValueError("import source must be a regular file")
                        staged_descriptor = coordination.open_file(
                            temporary,
                            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
                        )
                        with os.fdopen(staged_descriptor, "wb") as staged_stream:
                            copied_digest, copied_size = _copy_open_file(
                                source_stream, staged_stream, max_bytes=None)
                            staged_stream.flush()
                            os.fsync(staged_stream.fileno())
                        after = os.fstat(source_stream.fileno())
                    lexical = source_directory.stat_child(source_name)
                    if (
                        lexical is None
                        or _file_identity(after) != _file_identity(before)
                        or _file_identity(lexical) != _file_identity(before)
                    ):
                        raise AtomicStoreSourceChangedError("source changed during capture")
                    if copied_digest != item.expected_digest:
                        raise AtomicStoreSourceChangedError(
                            "source digest does not match expected_source_digest")
                    staged_state = coordination.stat_child(temporary)
                    if staged_state is None or not stat.S_ISREG(staged_state.st_mode):
                        raise AtomicStoreError("staged artifact is not a regular file")
                    staged_identity = _file_identity(staged_state)
                    published = False
                    try:
                        target_directory.link_from(
                            coordination, temporary, target_name, verify=False)
                        published = True
                        target_directory.fsync()
                        published_state = target_directory.stat_child(target_name)
                        if (
                            published_state is None
                            or _file_identity(published_state) != staged_identity
                            or _digest_pinned_file(target_directory, target_name)
                            != (copied_digest, copied_size)
                        ):
                            raise AtomicStoreError(
                                "published immutable file read-back mismatch")
                    except Exception:
                        if published:
                            store._rollback_immutable_publication(
                                coordination, target_directory, target_name,
                                staged_identity, copied_digest,
                            )
                        raise
                finally:
                    coordination.unlink(temporary, missing_ok=True)
            return ArtifactRecord(
                artifact_ref=item.artifact_ref, content_sha256=copied_digest,
                size_bytes=copied_size, media_type=item.media_type,
                file_ext=item.file_ext, created_at=created_at, producer=producer,
                metadata=item.metadata,
            )

        def check() -> None:
            if check_current is not None:
                check_current()

        try:
            remaining = iter(normalized)
            pending: set = set()
            limit = min(workers, len(normalized))
            with ThreadPoolExecutor(max_workers=limit,
                                    thread_name_prefix="artifact-import") as pool:
                try:
                    while True:
                        while len(pending) < limit:
                            check()
                            item = next(remaining, None)
                            if item is None:
                                break
                            pending.add(pool.submit(import_one, item))
                        if not pending:
                            break
                        completed, pending = wait(pending, return_when=FIRST_COMPLETED)
                        for future in completed:
                            record = future.result()
                            records[record.artifact_ref] = record
                finally:
                    for future in pending:
                        future.cancel()
                    # Leaving the pool drains running copies before unpinning.
            check()
            store._assert_root_identity()
            coordination.assert_unchanged()
            for directory in (*targets.values(), *sources.values()):
                directory.assert_unchanged()
        except PinnedDirectoryError as exc:
            raise AtomicStoreRootChangedError(
                "artifact, source or coordination directory topology changed"
            ) from exc
    return records


__all__ = ["DEFAULT_IMPORT_WORKERS", "ImmutableImport", "import_immutable_files"]
