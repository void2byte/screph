"""Reversible project commands for already-written artifact files."""

from __future__ import annotations

import hashlib
import os
import tempfile
from copy import deepcopy
from collections.abc import Callable, Mapping
from pathlib import Path

from .project_command import (
    CommandMetadata,
    ProjectCommand,
    TransitionDirection,
    TransitionPreparationError,
)
from .snapshot_values import snapshot_values_equal


def _digest(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _current_file_digest(path: Path, expected_size: int) -> str:
    try:
        with path.open("rb") as source:
            before = os.fstat(source.fileno())
            if before.st_size != expected_size:
                raise TransitionPreparationError(f"Artifact changed outside project history: {path}")
            digest = hashlib.sha256()
            remaining = expected_size + 1
            received = 0
            while remaining:
                chunk = source.read(min(1024 * 1024, remaining))
                if not chunk:
                    break
                received += len(chunk)
                remaining -= len(chunk)
                digest.update(chunk)
            after = os.fstat(source.fileno())
        if received != expected_size or (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise TransitionPreparationError(f"Artifact changed while reading: {path}")
        return digest.hexdigest()
    except FileNotFoundError:
        return "<missing>"
    except OSError as exc:
        raise TransitionPreparationError(f"Artifact is unavailable: {path}") from exc


def _atomic_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_name = ""
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            prefix=f".{path.name}.undo-",
            suffix=".tmp",
            dir=str(path.parent),
            delete=False,
        ) as stream:
            temp_name = stream.name
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, path)
    finally:
        if temp_name:
            try:
                Path(temp_name).unlink(missing_ok=True)
            except OSError:
                pass


class FileContentProjectCommand(ProjectCommand):
    """Restore exact file bytes and reject transitions after external edits."""

    def __init__(
        self,
        path: str | Path,
        *,
        before: bytes,
        after: bytes,
        label: str,
        generation: int,
        already_applied: bool = False,
    ) -> None:
        before_payload = bytes(before)
        after_payload = bytes(after)
        super().__init__(
            CommandMetadata(
                label=label,
                project_generation=generation,
                origin="user",
                estimated_bytes=len(before_payload) + len(after_payload),
            )
        )
        self._path = Path(path).expanduser().resolve()
        self._before = before_payload
        self._after = after_payload
        self._before_digest = _digest(before_payload)
        self._after_digest = _digest(after_payload)
        self._skip_first_redo = bool(already_applied)

    def _prepare_transition(self, direction: TransitionDirection):
        expected_digest = (
            self._after_digest
            if direction is TransitionDirection.UNDO
            else self._before_digest
        )
        if direction is TransitionDirection.REDO and self._skip_first_redo:
            expected_digest = self._after_digest
        expected_payload = self._after if expected_digest == self._after_digest else self._before
        target_digest = self._after_digest if direction is TransitionDirection.REDO else self._before_digest
        self.preparation_context.transition(
            ("artifact", self._path),
            read_current=lambda: _current_file_digest(self._path, len(expected_payload)),
            expected=expected_digest, target=target_digest,
            conflict=f"Artifact changed outside project history: {self._path}",
        )
        return None

    def _apply_prepared_transition(self, direction, prepared_payload) -> None:
        del prepared_payload
        if direction is TransitionDirection.REDO and self._skip_first_redo:
            self._skip_first_redo = False
            return
        _atomic_write(
            self._path,
            self._after if direction is TransitionDirection.REDO else self._before,
        )

    def _rollback_failed_transition(self, direction, error) -> None:
        del error
        _atomic_write(
            self._path,
            self._before if direction is TransitionDirection.REDO else self._after,
        )


class FileSetProjectCommand(ProjectCommand):
    """Restore a bounded set of related files as one project transition.

    Tree-module exports and similar derived documents update a JSON registry
    plus several sibling files.  Treating those files independently would
    leave a partially restored export when one command is undone.  ``None``
    denotes an absent file, allowing creation and removal to be represented
    without destructive directory operations.
    """

    def __init__(
        self,
        before: Mapping[str | Path, bytes | None],
        after: Mapping[str | Path, bytes | None],
        *,
        label: str,
        generation: int,
        restore_state: Callable[[object], None] | None = None,
        before_state: object = None,
        after_state: object = None,
        already_applied: bool = False,
    ) -> None:
        before_map = self._normalize(before)
        after_map = self._normalize(after)
        for path in set(before_map) | set(after_map):
            before_map.setdefault(path, None)
            after_map.setdefault(path, None)
        estimated = sum(
            len(payload or b"")
            for payload in tuple(before_map.values()) + tuple(after_map.values())
        )
        super().__init__(
            CommandMetadata(
                label=label,
                project_generation=generation,
                origin="user",
                estimated_bytes=estimated,
            )
        )
        self._before = before_map
        self._after = after_map
        self._before_digests = self._digests(before_map)
        self._after_digests = self._digests(after_map)
        self._restore_state = restore_state
        self._before_state = deepcopy(before_state)
        self._after_state = deepcopy(after_state)
        self._skip_first_redo = bool(already_applied)

    @staticmethod
    def _normalize(values: Mapping[str | Path, bytes | None]) -> dict[Path, bytes | None]:
        return {Path(path).resolve(): (None if payload is None else bytes(payload)) for path, payload in values.items()}

    @staticmethod
    def _digest(payload: bytes | None) -> str:
        return "<missing>" if payload is None else _digest(payload)

    @classmethod
    def _digests(cls, values: Mapping[Path, bytes | None]) -> dict[Path, str]:
        return {path: cls._digest(payload) for path, payload in values.items()}

    def _prepare_transition(self, direction: TransitionDirection):
        expected = self._after_digests if direction is TransitionDirection.UNDO else self._before_digests
        if direction is TransitionDirection.REDO and self._skip_first_redo:
            expected = self._after_digests
        payloads = self._after if expected is self._after_digests else self._before
        targets = self._after_digests if direction is TransitionDirection.REDO else self._before_digests
        for path, digest in expected.items():
            self.preparation_context.transition(
                ("artifact", path),
                read_current=lambda path=path: _current_file_digest(path, len(payloads[path] or b"")),
                expected=digest, target=targets[path],
                conflict=f"Artifact changed outside project history: {path}",
            )
        return None

    def _apply_prepared_transition(self, direction, prepared_payload) -> None:
        del prepared_payload
        if direction is TransitionDirection.REDO and self._skip_first_redo:
            self._skip_first_redo = False
            return
        target = self._after if direction is TransitionDirection.REDO else self._before
        self._restore_files(target)
        if self._restore_state is not None:
            self._restore_state(
                deepcopy(self._after_state if direction is TransitionDirection.REDO else self._before_state)
            )

    def _rollback_failed_transition(self, direction, error) -> None:
        del error
        target = self._before if direction is TransitionDirection.REDO else self._after
        self._restore_files(target)
        if self._restore_state is not None:
            self._restore_state(
                deepcopy(self._before_state if direction is TransitionDirection.REDO else self._after_state)
            )

    @classmethod
    def _restore_files(cls, values: Mapping[Path, bytes | None]) -> None:
        for path, payload in values.items():
            if payload is None:
                try:
                    path.unlink(missing_ok=True)
                except OSError as exc:
                    raise RuntimeError(f"Cannot remove artifact: {path}") from exc
                continue
            _atomic_write(path, payload)


def record_applied_file_replace(
    service,
    path: str | Path,
    *,
    before: bytes,
    after: bytes,
    label: str,
):
    """Push one artifact replacement that has already been applied."""
    if bytes(before) == bytes(after):
        return None
    command = FileContentProjectCommand(
        path,
        before=before,
        after=after,
        label=label,
        generation=service.project_generation,
        already_applied=True,
    )
    return service.execute(command)


def record_applied_file_set(
    service,
    before: Mapping[str | Path, bytes | None],
    after: Mapping[str | Path, bytes | None],
    *,
    label: str,
    restore_state: Callable[[object], None] | None = None,
    before_state: object = None,
    after_state: object = None,
):
    """Push one already-applied multi-file transition."""
    normalized_before = FileSetProjectCommand._normalize(before)
    normalized_after = FileSetProjectCommand._normalize(after)
    if normalized_before == normalized_after:
        if restore_state is None:
            return None
        if snapshot_values_equal(before_state, after_state):
            return None
    command = FileSetProjectCommand(
        normalized_before,
        normalized_after,
        label=label,
        generation=service.project_generation,
        restore_state=restore_state,
        before_state=before_state,
        after_state=after_state,
        already_applied=True,
    )
    return service.execute(command)
