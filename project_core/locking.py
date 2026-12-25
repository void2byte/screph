"""Cross-process OS-held locks for project edit and publication authority."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import stat
import time
from types import TracebackType
from typing import Mapping
from uuid import uuid4

from .serialization import canonical_json_bytes
from .safe_fs import PinnedDirectory, PinnedDirectoryError
from .validation import validate_utc_timestamp

MAX_LOCK_METADATA_BYTES = 16 * 1024
LOCK_FILE_PREFIX = b"0SCREPH-LOCK-V1\n"


class LockUnavailableError(TimeoutError):
    """Another process currently holds the requested lock."""


class LockStateError(RuntimeError):
    """A lock instance was used in an invalid lifecycle state."""


class _LockFileLinkedError(ValueError):
    """A newly published lock may still have its initializer's temporary link."""


def _required_text(value: object, field_name: str, *, max_length: int) -> str:
    if type(value) is not str or not value.strip() or len(value) > max_length:
        raise ValueError(f"{field_name} must be a non-empty bounded string")
    return value


@dataclass(frozen=True, slots=True)
class ProjectLockMetadata:
    project_id: str
    pid: int
    process_started_at: str
    nonce: str
    app_version: str

    def __post_init__(self) -> None:
        _required_text(self.project_id, "project_id", max_length=160)
        if isinstance(self.pid, bool) or not isinstance(self.pid, int) or self.pid <= 0:
            raise ValueError("pid must be a positive integer")
        _required_text(
            self.process_started_at,
            "process_started_at",
            max_length=64,
        )
        validate_utc_timestamp(self.process_started_at)
        _required_text(self.nonce, "nonce", max_length=160)
        _required_text(self.app_version, "app_version", max_length=64)

    def to_mapping(self) -> dict[str, object]:
        return {
            "app_version": self.app_version,
            "nonce": self.nonce,
            "pid": self.pid,
            "process_started_at": self.process_started_at,
            "project_id": self.project_id,
        }

    @classmethod
    def from_mapping(cls, payload: Mapping[str, object]) -> "ProjectLockMetadata":
        if not isinstance(payload, Mapping):
            raise TypeError("project lock metadata must be a mapping")
        required = {
            "app_version",
            "nonce",
            "pid",
            "process_started_at",
            "project_id",
        }
        if set(payload) != required:
            raise ValueError("project lock metadata fields must match exactly")
        return cls(
            project_id=payload["project_id"],
            pid=payload["pid"],
            process_started_at=payload["process_started_at"],
            nonce=payload["nonce"],
            app_version=payload["app_version"],
        )


def _lock_byte(stream: object, *, blocking: bool) -> None:
    if os.name == "nt":
        import msvcrt

        stream.seek(0)
        mode = msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK
        msvcrt.locking(stream.fileno(), mode, 1)
        return

    import fcntl

    flags = fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB)
    fcntl.flock(stream.fileno(), flags)


def _unlock_byte(stream: object) -> None:
    if os.name == "nt":
        import msvcrt

        stream.seek(0)
        msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        return

    import fcntl

    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


class AdvisoryFileLock:
    """A persistent-file diagnostic whose authority is the open OS lock handle."""

    def __init__(
        self,
        path: str | os.PathLike[str],
        *,
        timeout_seconds: float = 0.0,
        poll_interval_seconds: float = 0.05,
        metadata: Mapping[str, object] | None = None,
        pinned_parent: PinnedDirectory | None = None,
    ) -> None:
        candidate = Path(path).expanduser()
        if not candidate.is_absolute():
            raise ValueError("lock path must be absolute")
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not math.isfinite(float(timeout_seconds))
            or timeout_seconds < 0
        ):
            raise ValueError("timeout_seconds must be finite and non-negative")
        if (
            isinstance(poll_interval_seconds, bool)
            or not isinstance(poll_interval_seconds, (int, float))
            or not math.isfinite(float(poll_interval_seconds))
            or poll_interval_seconds <= 0
        ):
            raise ValueError("poll_interval_seconds must be finite and positive")
        encoded_metadata = None
        if metadata is not None:
            encoded_metadata = canonical_json_bytes(dict(metadata))
            if len(encoded_metadata) > MAX_LOCK_METADATA_BYTES:
                raise ValueError(
                    f"lock metadata exceeds {MAX_LOCK_METADATA_BYTES} bytes"
                )
        self.path = candidate.absolute()
        if pinned_parent is not None:
            if not pinned_parent.is_open:
                raise ValueError("pinned_parent must be open")
            if self.path.parent != pinned_parent.path:
                raise ValueError("lock path must be an immediate pinned_parent child")
        self.timeout_seconds = float(timeout_seconds)
        self.poll_interval_seconds = float(poll_interval_seconds)
        self.metadata = None if metadata is None else dict(metadata)
        self._encoded_metadata = encoded_metadata
        self._stream = None
        self._pinned_parent = pinned_parent
        self._owned_parent: PinnedDirectory | None = None

    @staticmethod
    def _initialize_lock_file(parent: PinnedDirectory, name: str) -> None:
        temporary = f"lock-init-{os.getpid()}-{uuid4().hex}"
        descriptor = parent.open_file(
            temporary,
            os.O_RDWR
            | os.O_CREAT
            | os.O_EXCL
            | getattr(os, "O_BINARY", 0),
        )
        try:
            with os.fdopen(descriptor, "w+b") as stream:
                stream.write(LOCK_FILE_PREFIX)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                parent.publish_new_file(temporary, name)
                parent.fsync()
            except FileExistsError:
                pass
        finally:
            parent.unlink(temporary, missing_ok=True)

    @staticmethod
    def _validate_open_lock_file(
        parent: PinnedDirectory,
        name: str,
        stream: object,
        *,
        validate_payload: bool,
    ) -> None:
        opened = os.fstat(stream.fileno())
        lexical = parent.stat_child(name)
        if (
            lexical is None
            or not stat.S_ISREG(opened.st_mode)
            or not stat.S_ISREG(lexical.st_mode)
            or (int(opened.st_dev), int(opened.st_ino))
            != (int(lexical.st_dev), int(lexical.st_ino))
        ):
            raise ValueError("lock file must be one unlinked regular Screph file")
        if opened.st_nlink != 1 or lexical.st_nlink != 1:
            raise _LockFileLinkedError("lock file must be one unlinked regular Screph file")
        if validate_payload:
            stream.seek(0)
            raw = stream.read(len(LOCK_FILE_PREFIX) + MAX_LOCK_METADATA_BYTES + 1)
            prefix = LOCK_FILE_PREFIX
        else:
            # Byte zero can be mandatorily locked by another Windows process.
            # The complete prefix is checked after this process acquires it.
            stream.seek(1)
            raw = stream.read(len(LOCK_FILE_PREFIX) - 1 + MAX_LOCK_METADATA_BYTES + 1)
            prefix = LOCK_FILE_PREFIX[1:]
        if not raw.startswith(prefix):
            raise ValueError("foreign or malformed lock file; refusing to overwrite it")
        if len(raw) > len(prefix) + MAX_LOCK_METADATA_BYTES:
            raise ValueError(f"lock metadata exceeds {MAX_LOCK_METADATA_BYTES} bytes")
        if validate_payload and raw[len(prefix) :]:
            payload = raw[len(prefix) :]
            decoded = json.loads(payload.decode("utf-8"))
            if not isinstance(decoded, dict):
                raise ValueError("lock metadata must be a JSON object")
            if canonical_json_bytes(decoded) != payload:
                raise ValueError("lock metadata must use exact canonical JSON bytes")
        parent.assert_unchanged()

    @property
    def is_held(self) -> bool:
        return self._stream is not None

    def acquire(self) -> "AdvisoryFileLock":
        if self._stream is not None:
            raise LockStateError("lock instance is already held")
        parent = self._pinned_parent
        if parent is None:
            parent = PinnedDirectory(self.path.parent)
            try:
                parent.__enter__()
            except PinnedDirectoryError as exc:
                raise ValueError("lock parent must be an existing real directory") from exc
            self._owned_parent = parent
        name = self.path.name
        stream = None
        try:
            # A persistent lock is initialized once, not on every acquisition.
            # Opening/validating it below still checks its actual inode, link
            # count and contents before granting authority. A concurrent first
            # initializer is handled by the existing no-clobber publication.
            if parent.stat_child(name) is None:
                self._initialize_lock_file(parent, name)
            descriptor = parent.open_file(
                name,
                os.O_RDWR | getattr(os, "O_BINARY", 0),
            )
            stream = os.fdopen(descriptor, "r+b")
            # Publication uses an atomic no-replace hardlink. Another creator
            # can open the final name before that initializer unlinks its temp.
            # Wait briefly, but never accept or write a multiply linked lock.
            initialization_deadline = time.monotonic() + max(0.25, self.timeout_seconds)
            while True:
                try:
                    self._validate_open_lock_file(
                        parent, name, stream, validate_payload=False,
                    )
                    break
                except _LockFileLinkedError:
                    if time.monotonic() >= initialization_deadline:
                        raise
                    time.sleep(0.01)
        except BaseException:
            if stream is not None:
                stream.close()
            if self._owned_parent is not None:
                self._owned_parent.close()
                self._owned_parent = None
            raise

        locked = False
        try:
            deadline = time.monotonic() + self.timeout_seconds
            while True:
                try:
                    _lock_byte(stream, blocking=False)
                    locked = True
                    break
                except (BlockingIOError, OSError) as exc:
                    if time.monotonic() >= deadline:
                        raise LockUnavailableError(
                            f"lock is held by another process: {self.path}"
                        ) from exc
                    time.sleep(
                        min(self.poll_interval_seconds, max(0.0, deadline - time.monotonic()))
                    )

            self._validate_open_lock_file(
                parent,
                name,
                stream,
                validate_payload=True,
            )
            if self.metadata is not None:
                encoded = self._encoded_metadata
                if encoded is None:
                    raise LockStateError("encoded lock metadata is unavailable")
                stream.seek(0)
                stream.write(LOCK_FILE_PREFIX + encoded)
                stream.truncate()
                stream.flush()
                os.fsync(stream.fileno())
                self._validate_open_lock_file(
                    parent,
                    name,
                    stream,
                    validate_payload=True,
                )
            self._stream = stream
            return self
        except BaseException:
            try:
                if locked:
                    _unlock_byte(stream)
            finally:
                stream.close()
                if self._owned_parent is not None:
                    self._owned_parent.close()
                    self._owned_parent = None
            raise

    def release(self) -> None:
        stream = self._stream
        if stream is None:
            raise LockStateError("lock instance is not held")
        self._stream = None
        try:
            _unlock_byte(stream)
        finally:
            stream.close()
            if self._owned_parent is not None:
                self._owned_parent.close()
                self._owned_parent = None

    def __enter__(self) -> "AdvisoryFileLock":
        return self.acquire()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.release()


def project_lock_path(project_root: str | os.PathLike[str]) -> Path:
    candidate = Path(project_root).expanduser()
    if not candidate.is_absolute() or not candidate.name:
        raise ValueError("project_root must be an absolute named path")
    try:
        root = candidate.resolve(strict=True)
        lexical = candidate.stat(follow_symlinks=False)
    except OSError as exc:
        raise ValueError("project_root must be an existing real directory") from exc
    is_junction = getattr(candidate, "is_junction", None)
    if (
        not stat.S_ISDIR(lexical.st_mode)
        or candidate.is_symlink()
        or (is_junction is not None and is_junction())
    ):
        raise ValueError("project_root must be an existing real directory")
    lexical_identity = str(candidate.absolute())
    canonical_identity = str(root)
    if os.name == "nt":
        lexical_identity = lexical_identity.casefold()
        canonical_identity = canonical_identity.casefold()
    if lexical_identity != canonical_identity:
        raise ValueError("project_root cannot traverse a path alias or link")
    identity = canonical_identity
    if os.name == "nt":
        identity = identity.casefold()
    key = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
    return root.parent / ".screph-locks" / f"project-{key}.lock"


class ProjectWriterLock(AdvisoryFileLock):
    def __init__(
        self,
        project_root: str | os.PathLike[str],
        metadata: ProjectLockMetadata,
        *,
        timeout_seconds: float = 0.0,
    ) -> None:
        lock_path = project_lock_path(project_root)
        self.project_root = Path(project_root).expanduser().resolve(strict=True)
        self.owner = metadata
        self._project_coordination: PinnedDirectory | None = None
        super().__init__(
            lock_path,
            timeout_seconds=timeout_seconds,
            metadata=metadata.to_mapping(),
        )

    def acquire(self) -> "ProjectWriterLock":
        if self._project_coordination is not None:
            raise LockStateError("project coordination directory is already pinned")
        coordination = PinnedDirectory(
            self.project_root.parent,
            (".screph-locks",),
            create=True,
        )
        coordination.__enter__()
        self._project_coordination = coordination
        self._pinned_parent = coordination
        try:
            super().acquire()
        except BaseException:
            self._pinned_parent = None
            self._project_coordination = None
            coordination.close()
            raise
        return self

    def release(self) -> None:
        coordination = self._project_coordination
        try:
            super().release()
        finally:
            self._pinned_parent = None
            self._project_coordination = None
            if coordination is not None:
                coordination.close()


def read_lock_metadata(path: str | os.PathLike[str]) -> dict[str, object] | None:
    candidate = Path(path).absolute()
    parent = PinnedDirectory(candidate.parent)
    # Byte zero is the cross-process authority and may be unreadable while an
    # owner holds the Windows byte-range lock.  Diagnostic metadata starts at
    # byte one so observers never need to touch the authoritative lock range.
    try:
        with parent:
            descriptor = parent.open_file(
                candidate.name,
                os.O_RDONLY | getattr(os, "O_BINARY", 0),
            )
            with os.fdopen(descriptor, "rb") as stream:
                opened = os.fstat(stream.fileno())
                if int(getattr(opened, "st_nlink", 1)) != 1:
                    raise ValueError("lock file must not be a hardlink")
                stream.seek(1)
                payload = stream.read(
                    len(LOCK_FILE_PREFIX) - 1 + MAX_LOCK_METADATA_BYTES + 1
                )
    except (FileNotFoundError, PinnedDirectoryError):
        return None
    prefix_tail = LOCK_FILE_PREFIX[1:]
    if not payload.startswith(prefix_tail):
        raise ValueError("foreign or malformed Screph lock file")
    payload = payload[len(prefix_tail) :]
    if not payload:
        return None
    if len(payload) > MAX_LOCK_METADATA_BYTES:
        raise ValueError(
            f"lock metadata exceeds {MAX_LOCK_METADATA_BYTES} bytes"
        )
    decoded = json.loads(payload.decode("utf-8"))
    if not isinstance(decoded, dict):
        raise ValueError("lock metadata must be a JSON object")
    if canonical_json_bytes(decoded) != payload:
        raise ValueError("lock metadata must use exact canonical JSON bytes")
    return ProjectLockMetadata.from_mapping(decoded).to_mapping()


__all__ = [
    "AdvisoryFileLock",
    "LockStateError",
    "LockUnavailableError",
    "LOCK_FILE_PREFIX",
    "MAX_LOCK_METADATA_BYTES",
    "ProjectLockMetadata",
    "ProjectWriterLock",
    "project_lock_path",
    "read_lock_metadata",
]
