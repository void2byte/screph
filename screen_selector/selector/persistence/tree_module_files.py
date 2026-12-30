"""Per-operation receipts for generated tree module files."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from tempfile import NamedTemporaryFile, mkstemp

from project_core.paths import resolve_artifact_ref, resolve_project_artifact_root
from utils.file_publication import publish_staged_file

logger = logging.getLogger(__name__)


class TreeModuleFiles:
    """Keep only actual replacements. No directory listing defines ownership."""

    def __init__(self, project_dir: Path, artifact_root_ref: str) -> None:
        self.project_dir = project_dir
        self.artifact_root_ref = artifact_root_ref
        self.before: dict[Path, bytes | None] = {}
        self.published: dict[Path, bytes] = {}

    def _check(self, path: Path) -> None:
        root = resolve_project_artifact_root(self.project_dir, self.artifact_root_ref)
        ref = path.relative_to(root / "modules")
        if len(ref.parts) < 2 or resolve_artifact_ref(root, f"modules/{ref.as_posix()}") != path:
            raise ValueError(f"Invalid tree module path: {path}")

    def _read(self, path: Path) -> bytes | None:
        self._check(path)
        try:
            return path.read_bytes()
        except FileNotFoundError:
            return None

    def write(self, path: Path, data: bytes) -> None:
        root = resolve_project_artifact_root(self.project_dir, self.artifact_root_ref)
        root.mkdir(parents=True, exist_ok=True)
        previous = self._read(path)
        if previous == data:
            return
        if path in self.published:
            raise ValueError(f"Conflicting writes to tree module file: {path}")
        path.parent.mkdir(parents=True, exist_ok=True)
        self._publish(path, data, previous)
        self.before[path] = previous
        self.published[path] = data

    def _publish(self, path: Path, data: bytes, expected: bytes | None) -> None:
        descriptor, name = mkstemp(dir=path.parent)
        staging = Path(name)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(data)
            if self._read(path) != expected:
                raise FileExistsError(f"Tree module file changed before publication: {path}")
            if expected is None:
                publish_staged_file(staging, path)
            else:
                # Do not retry a Windows sharing violation with a stale comparison.
                os.replace(staging, path)
        finally:
            try:
                staging.unlink(missing_ok=True)
            except OSError:
                logger.warning("Could not remove staging file %s", staging, exc_info=True)

    def rollback(self) -> list[str]:
        """Undo only our own versions, even when another writer edited one output."""
        conflicts = []
        for path, expected in reversed(self.published.items()):
            try:
                if self._read(path) != expected:
                    raise FileExistsError(f"Generated file changed before rollback: {path}")
                self._restore(path, expected, self.before[path])
            except (OSError, ValueError) as exc:
                logger.error("Tree module rollback conflict at %s: %s", path, exc)
                conflicts.append(str(path))
        return conflicts

    def _restore(self, path: Path, expected: bytes, previous: bytes | None) -> None:
        # Inspect the file actually detached from the name before deleting it.
        # If another writer won the race, return their version without overwrite.
        with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            detached = Path(stream.name)
        try:
            os.replace(path, detached)
        except OSError:
            detached.unlink(missing_ok=True)
            raise
        try:
            if detached.is_symlink() or detached.read_bytes() != expected:
                raise FileExistsError(f"Generated file changed during rollback: {path}")
            if previous is not None:
                self._publish(path, previous, None)
        except (OSError, ValueError):
            try:
                publish_staged_file(detached, path)
            except OSError:
                logger.exception("Concurrent version of %s preserved in %s", path, detached)
            raise
        detached.unlink()
