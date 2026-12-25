"""Request-scoped recovery journal for Builder workspace file edits."""

from __future__ import annotations

import os
import stat
import tempfile
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from ide_interaction.agent_handoff_v2.write_policy import WritePolicyEvaluator
from ..editor_documents.write_guards import editor_write_guard
from screph_process.messages import translate


class _RollbackConflict(RuntimeError):
    """The request no longer owns the state it intends to restore."""


class WorkspaceJournalError(ValueError):
    """Publication happened, but the request cannot claim recorded recovery."""

    code = 'workspace_post_commit_failed'


def _path_identity(path: Path):
    try:
        item = path.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(item.st_mode) or getattr(item, "st_file_attributes", 0) & 0x400:
        raise _RollbackConflict("Rollback target became a linked path")
    return (item.st_dev, item.st_ino, item.st_mode, item.st_size,
            item.st_mtime_ns, item.st_ctime_ns)


@dataclass
class WorkspaceFileChange:
    path: Path
    before_exists: bool
    before_text: str
    after_exists: bool
    after_text: str
    operations: list[str] = field(default_factory=list)
    history_conflict: bool = False

    @property
    def changed(self) -> bool:
        return (
            self.history_conflict
            or self.before_exists != self.after_exists
            or self.before_text != self.after_text
        )

    @property
    def change_kind(self) -> str:
        if not self.before_exists and self.after_exists:
            return "created"
        if self.before_exists and not self.after_exists:
            return "deleted"
        return "updated"

    def as_payload(
        self,
        *,
        request_id: str,
        status: str,
        recovery_error: str = "",
    ) -> dict[str, Any]:
        return {
            "request_id": request_id,
            "path": str(self.path),
            "before_exists": self.before_exists,
            "before_text": self.before_text,
            "after_exists": self.after_exists,
            "after_text": self.after_text,
            "change_kind": self.change_kind,
            "change_status": status,
            "operations": list(self.operations),
            "recovery_reason": "history_discontinuous" if self.history_conflict else "",
            "recovery_error": str(recovery_error or ""),
        }


@dataclass(frozen=True)
class WorkspaceRollbackResult:
    success: bool
    restored_paths: tuple[str, ...] = ()
    conflicts: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()

    def as_payload(self) -> dict[str, Any]:
        return {
            "success": self.success,
            "restored_paths": list(self.restored_paths),
            "conflicts": list(self.conflicts),
            "errors": list(self.errors),
        }

    def summary(self) -> str:
        if self.success:
            return translate(
                "CodeIntegrationMessages",
                "Откат Screph Code выполнен: файлов={count}.",
            ).format(count=len(self.restored_paths))
        parts = [translate(
            "CodeIntegrationMessages",
            "Безопасный откат Screph Code завершён не полностью.",
        )]
        if self.conflicts:
            parts.append(translate(
                "CodeIntegrationMessages",
                "Конфликтов={count}.",
            ).format(count=len(self.conflicts)))
        if self.errors:
            parts.append(translate(
                "CodeIntegrationMessages",
                "Ошибок={count}.",
            ).format(count=len(self.errors)))
        return " ".join(parts)


class WorkspaceChangeJournal:
    """Collect direct ``screph_file`` writes and restore them on request failure."""

    def __init__(self, workspace_root: Path, *, request_id: str | None = None,
                 write_policy: WritePolicyEvaluator | None = None) -> None:
        self.workspace_root = Path(workspace_root).resolve()
        self.request_id = str(request_id or uuid.uuid4().hex)
        self._changes: dict[Path, WorkspaceFileChange] = {}
        self._order: list[Path] = []
        self._write_policy = None
        self._policy_bound = False
        self._unrecorded: list[dict[str, Any]] = []
        if write_policy is not None:
            self.bind_write_policy(write_policy)

    def bind_write_policy(self, policy: WritePolicyEvaluator | None) -> None:
        """Bind the host's captured policy once, before accepting any effects."""
        if self._changes or self._unrecorded or (self._policy_bound and policy is not self._write_policy):
            raise ValueError('recovery policy cannot change during a request')
        if policy is not None and policy.workspace_root != self.workspace_root:
            raise ValueError('recovery policy belongs to another workspace')
        self._write_policy, self._policy_bound = policy, True

    def record_observation(self, *, tool_name: str, observation: object | None) -> None:
        try:
            self._record_observation(tool_name=tool_name, observation=observation)
        except Exception as error:
            if tool_name != 'screph_file' or getattr(observation, 'mutation_applied', False) is not True:
                raise
            failure = dict(request_id=self.request_id, path=str(getattr(observation, 'path', '') or ''),
                mutation_applied=True, change_status='journal_failed',
                before_exists=getattr(observation, 'prev_exist', None),
                before_text=getattr(observation, 'old_content', None),
                after_exists=getattr(observation, 'new_content', None) is not None,
                after_text=getattr(observation, 'new_content', None),
                change_kind=('created' if getattr(observation, 'prev_exist', None) is False else
                             'deleted' if getattr(observation, 'new_content', None) is None else 'updated'),
                operations=[getattr(observation, 'command', '')],
                recovery_error=str(error))
            self._unrecorded.append(failure)
            raise WorkspaceJournalError(
                f'File mutation was applied, but recovery journal failed: {error}. '
                'Do not repeat the mutation; inspect the file. Automatic rollback is incomplete.'
            ) from error

    def _record_observation(self, *, tool_name: str, observation: object | None) -> None:
        if str(tool_name or "").strip() != "screph_file" or observation is None:
            return
        # Tool success and filesystem publication are separate facts.
        if getattr(observation, "mutation_applied", False) is not True:
            return
        self._policy_bound = True
        command = str(getattr(observation, "command", "") or "").strip()
        if command not in {"create", "str_replace", "insert", "undo_edit"}:
            return
        raw_path = str(getattr(observation, "path", "") or "").strip()
        if not raw_path:
            raise ValueError("Published file mutation has no path")
        path = self._resolve_path(raw_path)
        old_content = getattr(observation, "old_content", None)
        new_content = getattr(observation, "new_content", None)
        before_exists = getattr(observation, "prev_exist", None)
        if (
            type(before_exists) is not bool
            or (before_exists and type(old_content) is not str)
            or (not before_exists and old_content is not None)
            or (new_content is not None and type(new_content) is not str)
        ):
            raise ValueError("Published file mutation has an invalid before/after receipt")
        before_text = old_content if before_exists else ""
        after_exists = new_content is not None
        after_text = new_content if after_exists else ""
        # Strict UTF-8 is reversible; never normalize newline or replace bytes.
        before_text.encode("utf-8")
        after_text.encode("utf-8")

        existing = self._changes.get(path)
        if existing is None:
            existing = WorkspaceFileChange(
                path=path,
                before_exists=before_exists,
                before_text=before_text,
                after_exists=after_exists,
                after_text=after_text,
                operations=[command],
            )
            self._changes[path] = existing
            self._order.append(path)
            return
        if (existing.after_exists, existing.after_text) != (before_exists, before_text):
            # Sticky per-request conflict, even if later bytes return to baseline.
            existing.history_conflict = True
        existing.after_exists = after_exists
        existing.after_text = after_text
        existing.operations.append(command)

    def changes(self) -> tuple[WorkspaceFileChange, ...]:
        return tuple(
            self._changes[path]
            for path in self._order
            if self._changes[path].changed
        )

    def applied_payload(self) -> list[dict[str, Any]]:
        return [
            change.as_payload(
                request_id=self.request_id,
                status="history_conflict" if change.history_conflict else "applied",
            )
            for change in self.changes()
        ] + [dict(row) for row in self._unrecorded]

    def rollback(self) -> WorkspaceRollbackResult:
        restored: list[str] = []
        conflicts: list[str] = []
        errors: list[str] = [f"{row['path']}: applied mutation was not journaled; {row['recovery_error']}"
                             for row in self._unrecorded]
        for change in reversed(self.changes()):
            path_text = str(change.path)
            try:
                with editor_write_guard(change.path) as dirty:
                    if dirty or change.history_conflict:
                        conflicts.append(path_text)
                        continue
                    expected_identity = _path_identity(change.path)

                    def check_publication():
                        try:
                            if (self._resolve_path(str(change.path)) != change.path
                                    or _path_identity(change.path) != expected_identity
                                    or not self._matches_after_state(change)
                                    or _path_identity(change.path) != expected_identity):
                                raise _RollbackConflict("Workspace file changed before rollback publication")
                        except (OSError, ValueError, RuntimeError) as exc:
                            raise _RollbackConflict("Workspace file changed before rollback publication") from exc

                    check_publication()
                    if change.before_exists:
                        _atomic_write_text(change.path, change.before_text,
                                           exclusive=not change.after_exists,
                                           before_publish=check_publication)
                    else:
                        check_publication()
                        change.path.unlink(missing_ok=True)
                    restored.append(path_text)
            except (_RollbackConflict, FileExistsError):
                conflicts.append(path_text)
            except Exception as exc:
                errors.append(f"{path_text}: {exc}")
        return WorkspaceRollbackResult(
            success=not conflicts and not errors,
            restored_paths=tuple(restored),
            conflicts=tuple(conflicts),
            errors=tuple(errors),
        )

    def rollback_payload(
        self,
        result: WorkspaceRollbackResult,
    ) -> list[dict[str, Any]]:
        conflicts = set(result.conflicts)
        payload: list[dict[str, Any]] = []
        for change in self.changes():
            path_text = str(change.path)
            matching_error = next(
                (
                    item
                    for item in result.errors
                    if item.startswith(path_text + ":")
                ),
                "",
            )
            if path_text in conflicts:
                status = "rollback_conflict"
                error = (
                    "" if change.history_conflict else
                    "Workspace file changed outside the Builder request."
                )
            elif matching_error:
                status = "rollback_failed"
                error = matching_error
            else:
                status = "rolled_back"
                error = ""
            payload.append(
                change.as_payload(
                    request_id=self.request_id,
                    status=status,
                    recovery_error=error,
                )
            )
        return payload + [dict(row, change_status='rollback_failed') for row in self._unrecorded]

    def _resolve_path(self, raw_path: str) -> Path:
        candidate = Path(raw_path)
        if '..' in str(raw_path).replace('\\', '/').split('/'):
            raise ValueError('parent path segments are forbidden')
        if not candidate.is_absolute():
            candidate = self.workspace_root / candidate
        if self._write_policy is not None:
            self._write_policy.assert_workspace_current()
            if candidate in self._write_policy.project_files or not candidate.is_relative_to(self.workspace_root):
                original = self._write_policy.resolve_project_file(candidate)
                self._write_policy.assert_write_allowed(raw_path=original, resolved_path=original)
                return original
        resolved = candidate.resolve()
        try:
            resolved.relative_to(self.workspace_root)
        except ValueError as exc:
            raise ValueError(
                f"Builder observation escaped workspace: {raw_path}"
            ) from exc
        return resolved

    @staticmethod
    def _matches_after_state(change: WorkspaceFileChange) -> bool:
        if not change.after_exists:
            return not os.path.lexists(change.path)
        if not change.path.is_file():
            return False
        expected = change.after_text.encode("utf-8")
        if change.path.stat().st_size != len(expected):
            return False
        with change.path.open("rb") as stream:
            return stream.read(len(expected) + 1) == expected


def _atomic_write_text(path: Path, text: str, *, exclusive=False, before_publish) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_text = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=str(path.parent),
    )
    temporary = Path(temporary_text)
    created = os.fstat(fd)
    identity = created.st_dev, created.st_ino, stat.S_IFMT(created.st_mode)

    def owns_staging():
        try:
            item = temporary.lstat()
        except FileNotFoundError:
            return False
        return (item.st_dev, item.st_ino, stat.S_IFMT(item.st_mode)) == identity

    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(text.encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        before_publish()
        if not owns_staging():
            raise _RollbackConflict("Rollback staging file was replaced")
        if exclusive:
            os.link(temporary, path)
        else:
            os.replace(temporary, path)
    finally:
        if owns_staging():
            temporary.unlink(missing_ok=True)
