"""Exact hash-lock bytes and operation-owned copies retained through child drain."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import stat
import tempfile

from .hash_locks import validate_hash_lock_text
from .install_process import InstallProcessError

MAX_LOCK_BYTES = 5 * 1024 * 1024


def _read(path):
    with path.open('rb') as stream:
        content = stream.read(MAX_LOCK_BYTES + 1)
        identity = os.fstat(stream.fileno())
    if not stat.S_ISREG(identity.st_mode) or not 0 < len(content) <= MAX_LOCK_BYTES:
        raise InstallProcessError('install_source_lock_invalid')
    return content, (identity.st_dev, identity.st_ino)


@dataclass(frozen=True)
class SourceHashLock:
    path: Path
    canonical_path: Path
    content: bytes
    sha256: str
    identity: tuple[int, int]

    @classmethod
    def capture(cls, path):
        path = Path(path).absolute()
        content, identity = _read(path)
        try:
            text = content.decode('utf-8')
        except UnicodeError as exc:
            raise InstallProcessError('install_source_lock_invalid') from exc
        if validate_hash_lock_text(text):
            raise InstallProcessError('install_source_lock_invalid')
        result = cls(path, path.resolve(strict=False), content, hashlib.sha256(content).hexdigest(), identity)
        result.verify()
        return result

    @property
    def text(self):
        return self.content.decode('utf-8')

    def verify(self):
        content, identity = _read(self.path)
        if (identity != self.identity or content != self.content
                or self.path.resolve(strict=False) != self.canonical_path):
            raise InstallProcessError('install_source_lock_changed')


@dataclass(frozen=True)
class InstallHashLockSnapshot:
    path: Path
    content: bytes
    sha256: str
    source: SourceHashLock
    identity: tuple[int, int]

    @classmethod
    def create(cls, *, directory, content, source, operation):
        if operation is None:
            raise InstallProcessError('install_owner_required')
        operation.checkpoint()
        source.verify()
        if validate_hash_lock_text(content.decode('utf-8')):
            raise InstallProcessError('install_source_lock_invalid')
        directory.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix='.l-', suffix='.txt', dir=directory)
        path = Path(name)
        native = os.fstat(fd)
        expected_identity = (native.st_dev, native.st_ino)

        def remove_owned_lock(candidate):
            try:
                current = candidate.lstat()
            except FileNotFoundError:
                return
            if (not stat.S_ISREG(current.st_mode)
                    or (current.st_dev, current.st_ino) != expected_identity):
                raise InstallProcessError('install_lock_cleanup_identity_changed')
            candidate.unlink()

        try:
            with os.fdopen(fd, 'wb') as stream:
                operation.retain_path(path, cleanup=remove_owned_lock)
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
                native = os.fstat(stream.fileno())
            result = cls(path, content, hashlib.sha256(content).hexdigest(), source,
                         (native.st_dev, native.st_ino))
            result.verify()
            return result
        except BaseException:
            try:
                operation.release_path(path)
            except Exception:
                # Keep the lease for finish_cleanup; do not replace the
                # primary verification/write failure with cleanup uncertainty.
                pass
            raise

    def verify(self):
        self.source.verify()
        content, identity = _read(self.path)
        if identity != self.identity or content != self.content:
            raise InstallProcessError('install_lock_snapshot_changed')
