"""Strict artifact publication and CAS-protected small pointer storage."""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import UTC, datetime
import hashlib
import os
from pathlib import Path
import re
import stat
from typing import Any, BinaryIO, Callable, ContextManager, Mapping
import uuid

from .locking import AdvisoryFileLock
from .paths import (
    ArtifactRef,
    ArtifactRefError,
    resolve_artifact_ref,
    validate_artifact_ref,
)
from .safe_fs import (
    PinnedDirectory,
    PinnedDirectoryCaseCollisionError,
    PinnedDirectoryError,
    PinnedDirectoryNotFoundError,
)
from .serialization import (
    MAX_CANONICAL_JSON_BYTES,
    canonical_json_bytes,
    freeze_json_mapping,
    parse_canonical_json_bytes,
    sha256_bytes,
    thaw_json_value,
)
from .validation import validate_sha256_digest, validate_utc_timestamp

MAX_POINTER_BYTES = 1024 * 1024
MAX_ARTIFACT_METADATA_BYTES = 64 * 1024
FILE_COPY_CHUNK_BYTES = 1024 * 1024

_FILE_EXT_PATTERN = re.compile(r"^[A-Za-z0-9]{0,16}$")
_MEDIA_TYPE_PATTERN = re.compile(
    r"^[a-z0-9][a-z0-9!#$&^_.+-]*/[a-z0-9][a-z0-9!#$&^_.+-]*$"
)
BytesValidator = Callable[[bytes], None]


class AtomicStoreError(RuntimeError):
    """Atomic publication could not preserve its contract."""


class AtomicStoreConflictError(AtomicStoreError):
    """The caller's expected file state is stale."""


class AtomicStoreRollbackError(AtomicStoreError):
    """Published read-back failed and the previous state could not be restored."""

    def __init__(
        self,
        message: str,
        *,
        recovery_path: Path | None = None,
    ) -> None:
        super().__init__(message)
        self.recovery_path = recovery_path


class AtomicStoreRootChangedError(AtomicStoreError):
    """The store path no longer names the directory opened by this instance."""


class AtomicStoreSourceChangedError(AtomicStoreError):
    """A source file changed while an immutable artifact was captured."""


def _utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True, slots=True)
class ArtifactRecord:
    """Strict neutral evidence for exact bytes; no legacy field aliases."""

    artifact_ref: str
    content_sha256: str
    size_bytes: int
    media_type: str = "application/octet-stream"
    file_ext: str = ""
    created_at: str = ""
    producer: str = ""
    metadata: Mapping[str, Any] = field(
        default_factory=dict
    )

    def __post_init__(self) -> None:
        validate_artifact_ref(self.artifact_ref)
        validate_sha256_digest(self.content_sha256)
        if (
            isinstance(self.size_bytes, bool)
            or not isinstance(self.size_bytes, int)
            or self.size_bytes < 0
        ):
            raise ValueError("size_bytes must be a non-negative integer")
        if (
            type(self.media_type) is not str
            or _MEDIA_TYPE_PATTERN.fullmatch(self.media_type) is None
        ):
            raise ValueError("media_type must be an exact lowercase MIME type")
        if type(self.file_ext) is not str or _FILE_EXT_PATTERN.fullmatch(self.file_ext) is None:
            raise ValueError("file_ext must be a short extension without a dot")
        validate_utc_timestamp(self.created_at)
        if type(self.producer) is not str or len(self.producer) > 160:
            raise ValueError("producer must be a bounded string")
        if not isinstance(self.metadata, Mapping):
            raise TypeError("metadata must be a mapping")
        frozen = freeze_json_mapping(self.metadata, label="metadata")
        encoded_metadata = canonical_json_bytes(thaw_json_value(frozen))
        if len(encoded_metadata) > MAX_ARTIFACT_METADATA_BYTES:
            raise ValueError(
                "metadata exceeds the "
                f"{MAX_ARTIFACT_METADATA_BYTES}-byte canonical JSON limit"
            )
        object.__setattr__(self, "metadata", frozen)

    def to_mapping(self) -> dict[str, Any]:
        return {
            "artifact_ref": self.artifact_ref,
            "content_sha256": self.content_sha256,
            "created_at": self.created_at,
            "file_ext": self.file_ext,
            "media_type": self.media_type,
            "metadata": thaw_json_value(self.metadata),
            "producer": self.producer,
            "size_bytes": self.size_bytes,
        }

    @classmethod
    def from_mapping(cls, payload: Mapping[str, Any]) -> "ArtifactRecord":
        if not isinstance(payload, Mapping):
            raise TypeError("artifact record must be a mapping")
        required = {
            "artifact_ref",
            "content_sha256",
            "created_at",
            "file_ext",
            "media_type",
            "metadata",
            "producer",
            "size_bytes",
        }
        if set(payload) != required:
            raise ValueError("artifact record fields must match the v1 contract exactly")
        return cls(**{key: payload[key] for key in required})


def _read_open_file(source: BinaryIO, *, max_bytes: int | None) -> bytes:
    payload = bytearray()
    while True:
        chunk = source.read(FILE_COPY_CHUNK_BYTES)
        if not chunk:
            break
        if max_bytes is not None and len(payload) + len(chunk) > max_bytes:
            raise ValueError(f"artifact exceeds byte limit {max_bytes}")
        payload.extend(chunk)
    return bytes(payload)


def _digest_open_file(source: BinaryIO) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    while True:
        chunk = source.read(FILE_COPY_CHUNK_BYTES)
        if not chunk:
            break
        digest.update(chunk)
        size += len(chunk)
    return f"sha256:{digest.hexdigest()}", size


def _copy_open_file(
    source: BinaryIO,
    destination: BinaryIO,
    *,
    max_bytes: int | None,
) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    while True:
        chunk = source.read(FILE_COPY_CHUNK_BYTES)
        if not chunk:
            break
        size += len(chunk)
        if max_bytes is not None and size > max_bytes:
            raise ValueError(f"source file exceeds byte limit {max_bytes}")
        destination.write(chunk)
        digest.update(chunk)
    return f"sha256:{digest.hexdigest()}", size


def _file_identity(file_stat: os.stat_result) -> tuple[int, int, int, int]:
    return (
        int(file_stat.st_dev),
        int(file_stat.st_ino),
        int(file_stat.st_size),
        int(file_stat.st_mtime_ns),
    )


def _directory_identity(directory_stat: os.stat_result) -> tuple[int, int]:
    return int(directory_stat.st_dev), int(directory_stat.st_ino)


class _ArtifactFileReader:
    """Shared pinned reads. Only the publisher initializes coordination directories."""

    def __init__(self, root_dir: str | os.PathLike[str], *, create: bool = False) -> None:
        self._batch = None
        root = Path(root_dir).expanduser()
        if not root.is_absolute():
            raise ValueError("store root must be absolute")
        if create:
            root.mkdir(parents=True, exist_ok=True)
        is_junction = getattr(root, "is_junction", None)
        if root.is_symlink() or (
            is_junction is not None and is_junction()
        ):
            raise ValueError("store root cannot be a symlink")
        self.root_dir = root.resolve(strict=True)
        root_stat = self.root_dir.stat(follow_symlinks=False)
        if not stat.S_ISDIR(root_stat.st_mode):
            raise ValueError("store root must be a directory")
        self._root_identity = _directory_identity(root_stat)

    def _artifact_directory(
        self,
        artifact_ref: str | ArtifactRef,
        *,
        create: bool,
    ) -> tuple[ContextManager[PinnedDirectory], str]:
        ref = artifact_ref if isinstance(artifact_ref, ArtifactRef) else ArtifactRef(artifact_ref)
        if self._batch is not None:
            return self._batch.directory(ref.parts[:-1], create=create), ref.parts[-1]
        return (
            PinnedDirectory(self.root_dir, ref.parts[:-1], create=create),
            ref.parts[-1],
        )

    @staticmethod
    def _assert_target_casefold_unique(
        directory: PinnedDirectory,
        name: str,
    ) -> None:
        matches = tuple(
            stored
            for stored in directory.list_names()
            if stored.casefold() == name.casefold()
        )
        if any(stored != name for stored in matches):
            raise ArtifactRefError(
                f"artifact target collides case-insensitively: {name!r} vs {matches!r}"
            )

    def _assert_guarded_file_stable(
        self,
        directory: PinnedDirectory,
        name: str,
        opened_before: os.stat_result,
        opened_after: os.stat_result,
    ) -> None:
        lexical = directory.stat_child(name)
        if (
            lexical is None
            or not stat.S_ISREG(lexical.st_mode)
            or _file_identity(opened_before) != _file_identity(opened_after)
            or _file_identity(opened_after) != _file_identity(lexical)
        ):
            raise AtomicStoreError("artifact changed identity during read")
        directory.assert_unchanged()
        self._assert_root_identity()

    def _read_guarded_file(
        self,
        directory: PinnedDirectory,
        name: str,
        *,
        max_bytes: int | None,
    ) -> bytes:
        descriptor = directory.open_file(
            name,
            os.O_RDONLY | getattr(os, "O_BINARY", 0),
        )
        with os.fdopen(descriptor, "rb") as stream:
            opened_before = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened_before.st_mode):
                raise AtomicStoreError("artifact target is not a regular file")
            if max_bytes is not None and opened_before.st_size > max_bytes:
                raise ValueError(f"artifact exceeds byte limit {max_bytes}")
            payload = _read_open_file(stream, max_bytes=max_bytes)
            opened_after = os.fstat(stream.fileno())
        self._assert_guarded_file_stable(
            directory,
            name,
            opened_before,
            opened_after,
        )
        return payload

    def _digest_guarded_file(
        self,
        directory: PinnedDirectory,
        name: str,
    ) -> tuple[str, int]:
        descriptor = directory.open_file(
            name,
            os.O_RDONLY | getattr(os, "O_BINARY", 0),
        )
        with os.fdopen(descriptor, "rb") as stream:
            opened_before = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened_before.st_mode):
                raise AtomicStoreError("artifact target is not a regular file")
            digest, size = _digest_open_file(stream)
            opened_after = os.fstat(stream.fileno())
        self._assert_guarded_file_stable(
            directory,
            name,
            opened_before,
            opened_after,
        )
        return digest, size

    def _assert_root_identity(self) -> None:
        is_junction = getattr(self.root_dir, "is_junction", None)
        if self.root_dir.is_symlink() or (
            is_junction is not None and is_junction()
        ):
            raise AtomicStoreRootChangedError("store root became a link-like path")
        try:
            current = self.root_dir.stat(follow_symlinks=False)
        except OSError as exc:
            raise AtomicStoreRootChangedError("store root is unavailable") from exc
        if (
            not stat.S_ISDIR(current.st_mode)
            or _directory_identity(current) != self._root_identity
        ):
            raise AtomicStoreRootChangedError("store root identity changed")

    def resolve_ref(self, artifact_ref: str | ArtifactRef, *, require_exists: bool = False) -> Path:
        self._assert_root_identity()
        resolved = resolve_artifact_ref(
            self.root_dir,
            artifact_ref,
            require_exists=require_exists,
        )
        self._assert_root_identity()
        return resolved

    def has_artifact(self, artifact_ref: str | ArtifactRef) -> bool:
        self._assert_root_identity()
        try:
            directory, name = self._artifact_directory(artifact_ref, create=False)
            with directory as directory:
                self._assert_root_identity()
                self._assert_target_casefold_unique(directory, name)
                child = directory.stat_child(name)
                result = child is not None and stat.S_ISREG(child.st_mode)
                directory.assert_unchanged()
                self._assert_root_identity()
                return result
        except (FileNotFoundError, PinnedDirectoryNotFoundError):
            self._assert_root_identity()
            return False
        except PinnedDirectoryCaseCollisionError as exc:
            raise ArtifactRefError(
                "artifact ref collides case-insensitively with stored topology"
            ) from exc
        except PinnedDirectoryError as exc:
            raise AtomicStoreRootChangedError(
                "artifact directory topology changed"
            ) from exc

    def read_bytes(
        self,
        artifact_ref: str | ArtifactRef,
        *,
        max_bytes: int | None = None,
    ) -> bytes:
        if max_bytes is not None:
            if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes < 0:
                raise ValueError("max_bytes must be a non-negative integer")
        try:
            directory, name = self._artifact_directory(artifact_ref, create=False)
            with directory as directory:
                self._assert_root_identity()
                self._assert_target_casefold_unique(directory, name)
                return self._read_guarded_file(
                    directory,
                    name,
                    max_bytes=max_bytes,
                )
        except PinnedDirectoryCaseCollisionError as exc:
            raise ArtifactRefError(
                "artifact ref collides case-insensitively with stored topology"
            ) from exc
        except PinnedDirectoryError as exc:
            raise AtomicStoreRootChangedError(
                "artifact directory topology changed"
            ) from exc

    def current_digest(self, artifact_ref: str | ArtifactRef) -> str | None:
        self._assert_root_identity()
        try:
            directory, name = self._artifact_directory(artifact_ref, create=False)
            with directory as directory:
                self._assert_root_identity()
                self._assert_target_casefold_unique(directory, name)
                if directory.stat_child(name) is None:
                    return None
                return self._digest_guarded_file(directory, name)[0]
        except (FileNotFoundError, PinnedDirectoryNotFoundError):
            self._assert_root_identity()
            return None
        except PinnedDirectoryCaseCollisionError as exc:
            raise ArtifactRefError(
                "artifact ref collides case-insensitively with stored topology"
            ) from exc
        except PinnedDirectoryError as exc:
            raise AtomicStoreRootChangedError(
                "artifact directory topology changed"
            ) from exc


class AtomicFileStore(_ArtifactFileReader):
    """Separate immutable creation from mutable pointer CAS publication."""

    def __init__(self, root_dir: str | os.PathLike[str]) -> None:
        super().__init__(root_dir, create=True)
        root_identity = str(self.root_dir)
        if os.name == "nt":
            root_identity = root_identity.casefold()
        store_key = hashlib.sha256(root_identity.encode("utf-8")).hexdigest()[:16]
        coordination_base = self.root_dir.parent
        coordination_parts = (".screph-locks", store_key)
        try:
            parent_stat = coordination_base.stat(follow_symlinks=False)
        except OSError as exc:
            raise ValueError("store parent is unavailable") from exc
        if int(parent_stat.st_dev) != self._root_identity[0]:
            # A project root may itself be a mount point. Hard-link publication
            # requires staging on the same volume, so keep coordination inside
            # that mounted root rather than silently failing with EXDEV later.
            coordination_base = self.root_dir
        self._coordination_base = coordination_base
        self.coordination_root = coordination_base.joinpath(*coordination_parts)
        self._coordination_parts = coordination_parts
        # Fail before accepting the store if its coordination authority is a
        # pre-existing symlink/junction or otherwise cannot be pinned.
        with self._coordination_directory():
            pass

    def _coordination_directory(self) -> ContextManager[PinnedDirectory]:
        if self._batch is not None:
            self._batch.require_owner()
            self._batch.coordination.assert_casefold_unambiguous()
            return nullcontext(self._batch.coordination)
        return PinnedDirectory(
            self._coordination_base,
            self._coordination_parts,
            create=True,
        )

    def _prepare_artifact_directory(
        self,
        artifact_ref: str | ArtifactRef,
    ) -> tuple[ContextManager[PinnedDirectory], str]:
        """Create one parent chain under the store-wide portable topology lock."""

        try:
            candidate, name = self._artifact_directory(artifact_ref, create=True)
            with self._coordination_directory() as coordination:
                topology = nullcontext() if self._batch is not None else AdvisoryFileLock(
                    coordination.child_path("topology.lock"),
                    timeout_seconds=10.0,
                    pinned_parent=coordination,
                )
                with topology:
                    with candidate as directory:
                        self._assert_root_identity()
                        directory.assert_unchanged()
        except PinnedDirectoryCaseCollisionError as exc:
            raise ArtifactRefError(
                "artifact ref collides case-insensitively with stored topology"
            ) from exc
        except PinnedDirectoryError as exc:
            raise AtomicStoreRootChangedError(
                "artifact or coordination directory topology changed"
            ) from exc
        return self._artifact_directory(artifact_ref, create=False)

    def _lock_name(self, artifact_ref: str) -> str:
        key = hashlib.sha256(artifact_ref.casefold().encode("utf-8")).hexdigest()[:24]
        return f"{key}.lock"

    def _stage_bytes(
        self,
        coordination: PinnedDirectory,
        payload: bytes,
        validator: BytesValidator | None,
    ) -> str:
        if validator is not None:
            validator(payload)
        temporary = f"stage-{uuid.uuid4().hex}"
        try:
            descriptor = coordination.open_file(
                temporary,
                os.O_WRONLY
                | os.O_CREAT
                | os.O_EXCL
                | getattr(os, "O_BINARY", 0),
            )
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            staged = self._read_guarded_file(
                coordination,
                temporary,
                max_bytes=len(payload),
            )
            if staged != payload:
                raise AtomicStoreError("staged artifact read-back mismatch")
            if validator is not None:
                validator(staged)
            return temporary
        except Exception:
            coordination.unlink(temporary, missing_ok=True)
            raise

    @staticmethod
    def _record(
        artifact_ref: str,
        payload: bytes,
        *,
        media_type: str,
        file_ext: str,
        producer: str,
        metadata: Mapping[str, Any] | None,
    ) -> ArtifactRecord:
        return ArtifactRecord(
            artifact_ref=artifact_ref,
            content_sha256=sha256_bytes(payload),
            size_bytes=len(payload),
            media_type=media_type,
            file_ext=file_ext,
            created_at=_utc_now(),
            producer=producer,
            metadata={} if metadata is None else metadata,
        )

    def _rollback_immutable_publication(
        self,
        coordination: PinnedDirectory,
        target_directory: PinnedDirectory,
        target_name: str,
        staged_identity: tuple[int, int, int, int],
        expected_digest: str,
    ) -> None:
        """Remove our publication only while its identity and content still match."""

        try:
            target_directory.assert_unchanged()
            coordination.assert_unchanged()
            self._assert_root_identity()
            current_state = target_directory.stat_child(target_name)
            if (
                current_state is None
                or not stat.S_ISREG(current_state.st_mode)
                or _file_identity(current_state) != staged_identity
            ):
                raise AtomicStoreError("published artifact changed before rollback")
            current_digest = self._digest_guarded_file(target_directory, target_name)[0]
            if current_digest != expected_digest:
                raise AtomicStoreError(
                    "published artifact content changed before rollback"
                )
            current_state = target_directory.stat_child(target_name)
            if current_state is None or _file_identity(current_state) != staged_identity:
                raise AtomicStoreError("published artifact changed during rollback")
            target_directory.unlink(target_name)
            target_directory.fsync()
        except Exception as rollback_error:
            raise AtomicStoreRollbackError(
                "immutable publication failed and rollback was not verified"
            ) from rollback_error

    def create_immutable_bytes(
        self,
        artifact_ref: str,
        data: bytes | bytearray | memoryview,
        *,
        media_type: str = "application/octet-stream",
        file_ext: str = "",
        producer: str = "",
        metadata: Mapping[str, Any] | None = None,
        validator: BytesValidator | None = None,
    ) -> ArtifactRecord:
        normalized = validate_artifact_ref(artifact_ref)
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise TypeError("data must be bytes-like")
        payload = bytes(data)
        record = self._record(
            normalized,
            payload,
            media_type=media_type,
            file_ext=file_ext,
            producer=producer,
            metadata=metadata,
        )
        target_directory, target_name = self._prepare_artifact_directory(normalized)
        try:
            with self._coordination_directory() as coordination, target_directory as target_directory:
                self._assert_root_identity()
                lock = AdvisoryFileLock(
                    coordination.child_path(self._lock_name(normalized)),
                    timeout_seconds=10.0,
                    pinned_parent=coordination,
                )
                with lock:
                    self._assert_root_identity()
                    self._assert_target_casefold_unique(
                        target_directory,
                        target_name,
                    )
                    if target_directory.stat_child(target_name) is not None:
                        raise FileExistsError(
                            "immutable artifact already exists: "
                            f"{target_directory.child_path(target_name)}"
                        )
                    temporary = self._stage_bytes(coordination, payload, validator)
                    published = False
                    try:
                        staged_state = coordination.stat_child(temporary)
                        if staged_state is None or not stat.S_ISREG(staged_state.st_mode):
                            raise AtomicStoreError("staged artifact is not a regular file")
                        staged_identity = _file_identity(staged_state)
                        self._assert_root_identity()
                        target_directory.link_from(
                            coordination,
                            temporary,
                            target_name,
                        )
                        published = True
                        target_directory.fsync()
                        persisted = self._read_guarded_file(
                            target_directory,
                            target_name,
                            max_bytes=len(payload),
                        )
                        if (
                            persisted != payload
                            or sha256_bytes(persisted) != record.content_sha256
                        ):
                            raise AtomicStoreError(
                                "published immutable artifact read-back mismatch"
                            )
                        if validator is not None:
                            validator(persisted)
                        target_directory.assert_unchanged()
                        coordination.assert_unchanged()
                        self._assert_root_identity()
                    except Exception:
                        if published:
                            self._rollback_immutable_publication(
                                coordination,
                                target_directory,
                                target_name,
                                staged_identity,
                                record.content_sha256,
                            )
                        raise
                    finally:
                        coordination.unlink(temporary, missing_ok=True)
        except PinnedDirectoryError as exc:
            raise AtomicStoreRootChangedError(
                "artifact or coordination directory topology changed"
            ) from exc
        return record

    def create_immutable_file(
        self,
        artifact_ref: str,
        source_path: str | os.PathLike[str],
        *,
        expected_source_digest: str | None = None,
        max_bytes: int | None = None,
        media_type: str = "application/octet-stream",
        file_ext: str = "",
        producer: str = "",
        metadata: Mapping[str, Any] | None = None,
    ) -> ArtifactRecord:
        """Stream a stable regular file into a no-overwrite artifact target."""

        normalized = validate_artifact_ref(artifact_ref)
        source = Path(source_path).expanduser()
        if not source.is_absolute():
            raise ValueError("source_path must be absolute")
        if source.is_symlink():
            raise ValueError("source_path cannot be a symlink")
        try:
            source_before = source.stat(follow_symlinks=False)
        except OSError as exc:
            raise FileNotFoundError(f"source file is unavailable: {source}") from exc
        if not stat.S_ISREG(source_before.st_mode):
            raise ValueError("source_path must name a regular file")
        if max_bytes is not None and (
            isinstance(max_bytes, bool)
            or not isinstance(max_bytes, int)
            or max_bytes < 0
        ):
            raise ValueError("max_bytes must be a non-negative integer")
        if max_bytes is not None and source_before.st_size > max_bytes:
            raise ValueError(f"source file exceeds byte limit {max_bytes}")
        if expected_source_digest is not None:
            validate_sha256_digest(expected_source_digest)

        created_at = _utc_now()
        # Validate all caller-owned record fields before any artifact is
        # published. The final digest is established by the streaming copy.
        ArtifactRecord(
            artifact_ref=normalized,
            content_sha256=(expected_source_digest or f"sha256:{'0' * 64}"),
            size_bytes=int(source_before.st_size),
            media_type=media_type,
            file_ext=file_ext,
            created_at=created_at,
            producer=producer,
            metadata={} if metadata is None else metadata,
        )

        target_directory, target_name = self._prepare_artifact_directory(normalized)
        try:
            with self._coordination_directory() as coordination, target_directory as target_directory:
                with AdvisoryFileLock(
                    coordination.child_path(self._lock_name(normalized)),
                    timeout_seconds=10.0,
                    pinned_parent=coordination,
                ):
                    self._assert_root_identity()
                    self._assert_target_casefold_unique(
                        target_directory,
                        target_name,
                    )
                    if target_directory.stat_child(target_name) is not None:
                        raise FileExistsError(
                            "immutable artifact already exists: "
                            f"{target_directory.child_path(target_name)}"
                        )

                    open_flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
                    if os.name != "nt":
                        open_flags |= getattr(os, "O_NOFOLLOW", 0)
                    descriptor = os.open(source, open_flags)
                    temporary = f"stage-{uuid.uuid4().hex}"
                    try:
                        try:
                            source_stream = os.fdopen(descriptor, "rb")
                        except Exception:
                            os.close(descriptor)
                            raise
                        with source_stream:
                            source_opened = os.fstat(source_stream.fileno())
                            if (
                                not stat.S_ISREG(source_opened.st_mode)
                                or _file_identity(source_opened)
                                != _file_identity(source_before)
                            ):
                                raise AtomicStoreSourceChangedError(
                                    "source identity changed before capture"
                                )
                            staged_descriptor = coordination.open_file(
                                temporary,
                                os.O_WRONLY
                                | os.O_CREAT
                                | os.O_EXCL
                                | getattr(os, "O_BINARY", 0),
                            )
                            with os.fdopen(staged_descriptor, "wb") as staged_stream:
                                copied_digest, copied_size = _copy_open_file(
                                    source_stream,
                                    staged_stream,
                                    max_bytes=max_bytes,
                                )
                                staged_stream.flush()
                                os.fsync(staged_stream.fileno())
                            source_after = os.fstat(source_stream.fileno())
                        try:
                            source_path_after = source.stat(follow_symlinks=False)
                        except OSError as exc:
                            raise AtomicStoreSourceChangedError(
                                "source path changed during capture"
                            ) from exc
                        if (
                            _file_identity(source_after) != _file_identity(source_before)
                            or _file_identity(source_path_after)
                            != _file_identity(source_before)
                        ):
                            raise AtomicStoreSourceChangedError(
                                "source changed during capture"
                            )
                        if (
                            expected_source_digest is not None
                            and copied_digest != expected_source_digest
                        ):
                            raise AtomicStoreSourceChangedError(
                                "source digest does not match expected_source_digest"
                            )
                        staged_digest, staged_size = self._digest_guarded_file(
                            coordination,
                            temporary,
                        )
                        if staged_digest != copied_digest or staged_size != copied_size:
                            raise AtomicStoreError("staged file read-back mismatch")
                        record = ArtifactRecord(
                            artifact_ref=normalized,
                            content_sha256=copied_digest,
                            size_bytes=copied_size,
                            media_type=media_type,
                            file_ext=file_ext,
                            created_at=created_at,
                            producer=producer,
                            metadata={} if metadata is None else metadata,
                        )

                        published = False
                        try:
                            staged_state = coordination.stat_child(temporary)
                            if staged_state is None or not stat.S_ISREG(staged_state.st_mode):
                                raise AtomicStoreError("staged artifact is not a regular file")
                            staged_identity = _file_identity(staged_state)
                            target_directory.link_from(
                                coordination,
                                temporary,
                                target_name,
                            )
                            published = True
                            target_directory.fsync()
                            persisted_digest, persisted_size = self._digest_guarded_file(
                                target_directory,
                                target_name,
                            )
                            if (
                                persisted_digest != copied_digest
                                or persisted_size != copied_size
                            ):
                                raise AtomicStoreError(
                                    "published immutable file read-back mismatch"
                                )
                            target_directory.assert_unchanged()
                            coordination.assert_unchanged()
                            self._assert_root_identity()
                        except Exception:
                            if published:
                                self._rollback_immutable_publication(
                                    coordination,
                                    target_directory,
                                    target_name,
                                    staged_identity,
                                    record.content_sha256,
                                )
                            raise
                        return record
                    finally:
                        coordination.unlink(temporary, missing_ok=True)
        except PinnedDirectoryError as exc:
            raise AtomicStoreRootChangedError(
                "artifact or coordination directory topology changed"
            ) from exc

    def import_immutable_files(
        self,
        source_root: str | os.PathLike[str],
        items,
        *,
        producer: str = "",
        workers: int | None = None,
        check_current: Callable[[], None] | None = None,
    ) -> dict[str, ArtifactRecord]:
        """Copy many files of another tree as immutable artifacts in one pinned batch.

        Same per-file guarantees as ``create_immutable_file``; directory
        chains, root identity and the topology lock are established once.
        See ``project_core.storage_import``.
        """
        from .storage_import import DEFAULT_IMPORT_WORKERS, import_immutable_files

        return import_immutable_files(
            self, source_root, items, producer=producer,
            workers=DEFAULT_IMPORT_WORKERS if workers is None else workers,
            check_current=check_current,
        )

    def _assert_pointer_state(
        self,
        directory: PinnedDirectory,
        name: str,
        *,
        expected_identity: tuple[int, int, int, int] | None,
        expected_digest: str | None,
    ) -> None:
        """Reject drift observed before publication, including same-byte swaps.

        The per-ref lock serializes cooperating writers. This final observation
        cannot provide an OS-level CAS against noncooperating external writes.
        """
        self._assert_target_casefold_unique(directory, name)
        current = directory.stat_child(name)
        if expected_identity is None:
            if current is not None:
                raise AtomicStoreConflictError("pointer was expected to be absent")
            return
        if (current is None or not stat.S_ISREG(current.st_mode)
                or _file_identity(current) != expected_identity):
            raise AtomicStoreConflictError("pointer file identity changed")
        if self._digest_guarded_file(directory, name)[0] != expected_digest:
            raise AtomicStoreConflictError("pointer digest changed")
        current = directory.stat_child(name)
        if (current is None or not stat.S_ISREG(current.st_mode)
                or _file_identity(current) != expected_identity):
            raise AtomicStoreConflictError("pointer file identity changed during validation")

    def publish_pointer_bytes(
        self,
        artifact_ref: str,
        data: bytes | bytearray | memoryview,
        *,
        expected_current_digest: str | None,
        media_type: str = "application/octet-stream",
        file_ext: str = "",
        producer: str = "",
        metadata: Mapping[str, Any] | None = None,
        validator: BytesValidator | None = None,
    ) -> ArtifactRecord:
        normalized = validate_artifact_ref(artifact_ref)
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise TypeError("data must be bytes-like")
        payload = bytes(data)
        if len(payload) > MAX_POINTER_BYTES:
            raise ValueError(f"mutable pointer exceeds {MAX_POINTER_BYTES} bytes")
        if expected_current_digest is not None:
            validate_sha256_digest(expected_current_digest)
        record = self._record(
            normalized,
            payload,
            media_type=media_type,
            file_ext=file_ext,
            producer=producer,
            metadata=metadata,
        )

        target_directory, target_name = self._prepare_artifact_directory(normalized)
        try:
            with self._coordination_directory() as coordination, target_directory as target_directory:
                with AdvisoryFileLock(
                    coordination.child_path(self._lock_name(normalized)),
                    timeout_seconds=10.0,
                    pinned_parent=coordination,
                ):
                    self._assert_root_identity()
                    self._assert_target_casefold_unique(
                        target_directory,
                        target_name,
                    )
                    target_state = target_directory.stat_child(target_name)
                    exists = target_state is not None
                    target_identity = _file_identity(target_state) if exists else None
                    if exists and not stat.S_ISREG(target_state.st_mode):
                        raise AtomicStoreError("pointer target is not a regular file")
                    if expected_current_digest is None:
                        if exists:
                            raise AtomicStoreConflictError(
                                "pointer was expected to be absent"
                            )
                    else:
                        if not exists:
                            raise AtomicStoreConflictError(
                                "pointer was expected to exist"
                            )
                        actual = self._digest_guarded_file(
                            target_directory,
                            target_name,
                        )[0]
                        if actual != expected_current_digest:
                            raise AtomicStoreConflictError(
                                "pointer digest changed: "
                                f"expected {expected_current_digest}, got {actual}"
                            )
                        # Bind the accepted digest to the same file observed
                        # before the guarded read, rather than a same-byte swap.
                        current = target_directory.stat_child(target_name)
                        if current is None or _file_identity(current) != target_identity:
                            raise AtomicStoreConflictError("pointer file identity changed")

                    temporary = self._stage_bytes(
                        coordination,
                        payload,
                        validator,
                    )
                    backup: str | None = None
                    preserve_backup = False
                    published = False
                    try:
                        staged_state = coordination.stat_child(temporary)
                        if staged_state is None or not stat.S_ISREG(staged_state.st_mode):
                            raise AtomicStoreError("staged pointer is not a regular file")
                        staged_identity = _file_identity(staged_state)
                        self._assert_root_identity()
                        self._assert_pointer_state(
                            target_directory, target_name,
                            expected_identity=target_identity,
                            expected_digest=expected_current_digest,
                        )
                        if exists:
                            backup = f"backup-{uuid.uuid4().hex}"
                            coordination.link_from(
                                target_directory,
                                target_name,
                                backup,
                            )
                            self._assert_pointer_state(
                                coordination, backup,
                                expected_identity=target_identity,
                                expected_digest=expected_current_digest,
                            )
                            # A different file may have replaced the target
                            # while the accepted inode was linked as backup.
                            self._assert_pointer_state(
                                target_directory, target_name,
                                expected_identity=target_identity,
                                expected_digest=expected_current_digest,
                            )
                            target_directory.replace_from(
                                coordination,
                                temporary,
                                target_name,
                            )
                            published = True
                        else:
                            target_directory.link_from(
                                coordination,
                                temporary,
                                target_name,
                            )
                            published = True
                            coordination.unlink(temporary, missing_ok=True)
                        target_directory.fsync()
                        persisted = self._read_guarded_file(
                            target_directory,
                            target_name,
                            max_bytes=len(payload),
                        )
                        if (
                            persisted != payload
                            or sha256_bytes(persisted) != record.content_sha256
                        ):
                            raise AtomicStoreError(
                                "published pointer read-back mismatch"
                            )
                        if validator is not None:
                            validator(persisted)
                        target_directory.assert_unchanged()
                        coordination.assert_unchanged()
                        self._assert_root_identity()
                    except Exception:
                        if published:
                            try:
                                target_directory.assert_unchanged()
                                coordination.assert_unchanged()
                                self._assert_root_identity()
                                current_state = target_directory.stat_child(target_name)
                                if (
                                    current_state is None
                                    or not stat.S_ISREG(current_state.st_mode)
                                    or _file_identity(current_state) != staged_identity
                                ):
                                    raise AtomicStoreError(
                                        "published pointer changed before rollback"
                                    )
                                current_digest = self._digest_guarded_file(
                                    target_directory,
                                    target_name,
                                )[0]
                                if current_digest != record.content_sha256:
                                    raise AtomicStoreError(
                                        "published pointer content changed before rollback"
                                    )
                                if backup is None:
                                    target_directory.unlink(
                                        target_name,
                                        missing_ok=True,
                                    )
                                else:
                                    self._assert_pointer_state(
                                        coordination, backup,
                                        expected_identity=target_identity,
                                        expected_digest=expected_current_digest,
                                    )
                                    self._assert_pointer_state(
                                        target_directory, target_name,
                                        expected_identity=staged_identity,
                                        expected_digest=record.content_sha256,
                                    )
                                    target_directory.replace_from(
                                        coordination,
                                        backup,
                                        target_name,
                                    )
                                    backup = None
                                    restored = self._digest_guarded_file(
                                        target_directory,
                                        target_name,
                                    )[0]
                                    if restored != expected_current_digest:
                                        raise AtomicStoreError(
                                            "restored pointer digest does not match expected state"
                                        )
                                target_directory.fsync()
                            except Exception as rollback_error:
                                recovery_path = (
                                    coordination.child_path(backup)
                                    if backup is not None
                                    else None
                                )
                                preserve_backup = recovery_path is not None
                                raise AtomicStoreRollbackError(
                                    "pointer publication failed and rollback was not verified",
                                    recovery_path=recovery_path,
                                ) from rollback_error
                        raise
                    finally:
                        coordination.unlink(temporary, missing_ok=True)
                        if backup is not None and not preserve_backup:
                            coordination.unlink(backup, missing_ok=True)
                            coordination.fsync()
        except PinnedDirectoryError as exc:
            raise AtomicStoreRootChangedError(
                "artifact or coordination directory topology changed"
            ) from exc

        return record

    def create_pointer_json(
        self,
        artifact_ref: str,
        payload: Mapping[str, Any],
        *,
        revision_field: str,
        previous_digest_field: str | None = None,
        validator: BytesValidator | None = None,
        producer: str = "",
    ) -> ArtifactRecord:
        document = dict(payload)
        revision = document.get(revision_field)
        if isinstance(revision, bool) or not isinstance(revision, int) or revision != 1:
            raise ValueError(f"new pointer {revision_field} must equal 1")
        if previous_digest_field is not None and document.get(previous_digest_field) is not None:
            raise ValueError(f"new pointer {previous_digest_field} must be null")
        return self.publish_pointer_bytes(
            artifact_ref,
            canonical_json_bytes(document),
            expected_current_digest=None,
            media_type="application/json",
            file_ext="json",
            producer=producer,
            validator=validator,
        )

    def replace_pointer_json(
        self,
        artifact_ref: str,
        payload: Mapping[str, Any],
        *,
        expected_current_digest: str,
        expected_revision: int,
        revision_field: str,
        previous_digest_field: str | None = None,
        validator: BytesValidator | None = None,
        producer: str = "",
    ) -> ArtifactRecord:
        validate_sha256_digest(expected_current_digest)
        if (
            isinstance(expected_revision, bool)
            or not isinstance(expected_revision, int)
            or expected_revision < 1
        ):
            raise ValueError("expected_revision must be a positive integer")
        current = parse_canonical_json_bytes(
            self.read_bytes(artifact_ref, max_bytes=MAX_POINTER_BYTES),
            max_bytes=MAX_POINTER_BYTES,
        )
        if (
            not isinstance(current, dict)
            or type(current.get(revision_field)) is not int
            or current.get(revision_field) != expected_revision
        ):
            raise AtomicStoreConflictError("pointer revision changed")
        document = dict(payload)
        if (
            type(document.get(revision_field)) is not int
            or document.get(revision_field) != expected_revision + 1
        ):
            raise ValueError(f"replacement {revision_field} must increment exactly once")
        if (
            previous_digest_field is not None
            and document.get(previous_digest_field) != expected_current_digest
        ):
            raise ValueError(
                f"replacement {previous_digest_field} must reference the current pointer"
            )
        return self.publish_pointer_bytes(
            artifact_ref,
            canonical_json_bytes(document),
            expected_current_digest=expected_current_digest,
            media_type="application/json",
            file_ext="json",
            producer=producer,
            validator=validator,
        )


class ArtifactReader:
    """Read an existing artifact tree without creating the root, lock directories or write handles."""

    def __init__(self, root_dir: str | os.PathLike[str]) -> None:
        self._atomic = _ArtifactFileReader(root_dir)
        self.root_dir = self._atomic.root_dir

    def resolve_ref(self, artifact_ref: str) -> Path:
        return self._atomic.resolve_ref(artifact_ref)

    def has_artifact(self, artifact_ref: str) -> bool:
        return self._atomic.has_artifact(artifact_ref)

    def current_digest(self, artifact_ref: str) -> str | None:
        return self._atomic.current_digest(artifact_ref)

    def read_bytes(
        self,
        artifact_ref: str,
        *,
        max_bytes: int | None = None,
    ) -> bytes:
        return self._atomic.read_bytes(artifact_ref, max_bytes=max_bytes)

    def load_json(self, artifact_ref: str) -> Any:
        return parse_canonical_json_bytes(
            self._atomic.read_bytes(
                artifact_ref,
                max_bytes=MAX_CANONICAL_JSON_BYTES,
            ),
            max_bytes=MAX_CANONICAL_JSON_BYTES,
        )


class ArtifactStore(ArtifactReader):
    """Repository-wide artifact facade backed by strict publication primitives."""

    def __init__(self, root_dir: str | os.PathLike[str]) -> None:
        self._atomic = AtomicFileStore(root_dir)
        self.root_dir = self._atomic.root_dir
        self.manifests_dir = self.root_dir / "manifests"

    def pinned_batch(self):
        """Reuse pinned directories; close the batch before rotating its root."""
        from .storage_batch import PinnedStoreBatch

        return PinnedStoreBatch(self._atomic)

    def write_bytes(
        self,
        artifact_ref: str,
        data: bytes | bytearray | memoryview,
        *,
        media_type: str = "application/octet-stream",
        file_ext: str = "",
        producer: str = "",
        metadata: Mapping[str, Any] | None = None,
    ) -> ArtifactRecord:
        return self._atomic.create_immutable_bytes(
            artifact_ref,
            data,
            media_type=media_type,
            file_ext=file_ext,
            producer=producer,
            metadata=metadata,
        )

    def write_file(
        self,
        artifact_ref: str,
        source_path: str | os.PathLike[str],
        *,
        expected_source_digest: str | None = None,
        max_bytes: int | None = None,
        media_type: str = "application/octet-stream",
        file_ext: str = "",
        producer: str = "",
        metadata: Mapping[str, Any] | None = None,
    ) -> ArtifactRecord:
        return self._atomic.create_immutable_file(
            artifact_ref,
            source_path,
            expected_source_digest=expected_source_digest,
            max_bytes=max_bytes,
            media_type=media_type,
            file_ext=file_ext,
            producer=producer,
            metadata=metadata,
        )

    def import_files(
        self,
        source_root: str | os.PathLike[str],
        items,
        *,
        producer: str = "",
        workers: int | None = None,
        check_current: Callable[[], None] | None = None,
    ) -> dict[str, ArtifactRecord]:
        """Import ``ImmutableImport`` items from another tree (bulk ``write_file``)."""
        return self._atomic.import_immutable_files(
            source_root, items, producer=producer, workers=workers,
            check_current=check_current,
        )

    def replace_bytes(
        self,
        artifact_ref: str,
        data: bytes | bytearray | memoryview,
        *,
        expected_current_digest: str,
        media_type: str = "application/octet-stream",
        file_ext: str = "",
        producer: str = "",
        metadata: Mapping[str, Any] | None = None,
    ) -> ArtifactRecord:
        return self._atomic.publish_pointer_bytes(
            artifact_ref,
            data,
            expected_current_digest=expected_current_digest,
            media_type=media_type,
            file_ext=file_ext,
            producer=producer,
            metadata=metadata,
        )

    def write_json(
        self,
        artifact_ref: str,
        payload: Mapping[str, Any],
        *,
        producer: str = "",
        metadata: Mapping[str, Any] | None = None,
    ) -> ArtifactRecord:
        encoded = canonical_json_bytes(dict(payload))
        if len(encoded) > MAX_CANONICAL_JSON_BYTES:
            raise ValueError(
                f"canonical JSON artifact exceeds {MAX_CANONICAL_JSON_BYTES} bytes"
            )
        return self.write_bytes(
            artifact_ref,
            encoded,
            media_type="application/json",
            file_ext="json",
            producer=producer,
            metadata=metadata,
        )

    def replace_json(
        self,
        artifact_ref: str,
        payload: Mapping[str, Any],
        *,
        expected_current_digest: str,
        producer: str = "",
        metadata: Mapping[str, Any] | None = None,
    ) -> ArtifactRecord:
        encoded = canonical_json_bytes(dict(payload))
        if len(encoded) > MAX_CANONICAL_JSON_BYTES:
            raise ValueError(
                f"canonical JSON artifact exceeds {MAX_CANONICAL_JSON_BYTES} bytes"
            )
        return self.replace_bytes(
            artifact_ref,
            encoded,
            expected_current_digest=expected_current_digest,
            media_type="application/json",
            file_ext="json",
            producer=producer,
            metadata=metadata,
        )

    def manifest_path(self, name: str) -> Path:
        if type(name) is not str or not name:
            raise ValueError("manifest name is required")
        manifest_name = name if name.endswith(".json") else f"{name}.json"
        return self.resolve_ref(f"manifests/{manifest_name}")

    def write_manifest(
        self,
        name: str,
        payload: Mapping[str, Any],
        *,
        expected_current_digest: str | None,
    ) -> Path:
        path = self.manifest_path(name)
        ref = path.relative_to(self.root_dir).as_posix()
        if not isinstance(payload, Mapping):
            raise TypeError("manifest payload must be a mapping")
        self._atomic.publish_pointer_bytes(
            ref,
            canonical_json_bytes(dict(payload)),
            expected_current_digest=expected_current_digest,
            media_type="application/json",
            file_ext="json",
        )
        return path

    def load_manifest(self, name: str) -> Any:
        path = self.manifest_path(name)
        ref = path.relative_to(self.root_dir).as_posix()
        return parse_canonical_json_bytes(
            self._atomic.read_bytes(ref, max_bytes=MAX_POINTER_BYTES),
            max_bytes=MAX_POINTER_BYTES,
        )


__all__ = [
    "FILE_COPY_CHUNK_BYTES",
    "MAX_ARTIFACT_METADATA_BYTES",
    "MAX_POINTER_BYTES",
    "ArtifactRecord",
    "ArtifactReader",
    "ArtifactStore",
    "AtomicFileStore",
    "AtomicStoreConflictError",
    "AtomicStoreError",
    "AtomicStoreRollbackError",
    "AtomicStoreRootChangedError",
    "AtomicStoreSourceChangedError",
]
