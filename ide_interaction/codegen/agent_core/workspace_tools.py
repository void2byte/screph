"""SDK-independent, guarded tools for a Screph Code workspace.

Agent runtimes adapt :class:`WorkspaceToolService` results to their own tool
protocols.  This module deliberately has no dependency on an agent SDK.
"""

from __future__ import annotations

import base64
import fnmatch
import json
import mimetypes
import os
import stat
import tempfile
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ide_interaction.agent_handoff_v2.write_policy import (
    WritePolicyEvaluator,
    WritePolicyViolation,
)
from runtime.agent_hosts.general_stop import CODE as ALL_STOPPED, general_stop
from ..editor_documents.write_guards import EditorFileOperationError, editor_write_guard
from .workspace_commands import run_workspace_command

MAX_FILE_VIEW_CHARS = 24_000
MAX_DIRECTORY_ENTRIES = 200
MAX_SEARCH_RESULTS = 120
MAX_SEARCH_OUTPUT_CHARS = 18_000
MAX_COMMAND_OUTPUT_CHARS = 18_000
DEFAULT_COMMAND_TIMEOUT_SECONDS = 30.0
MAX_IMAGE_VIEW_BYTES = 20 * 1024 * 1024
MAX_TEXT_FILE_BYTES = 4 * 1024 * 1024
IMAGE_EXTENSIONS = {".bmp", ".gif", ".jpeg", ".jpg", ".png", ".webp"}
SKIP_DIR_NAMES = {".git", ".hg", ".svn", ".venv", "__pycache__", "node_modules"}


class DirtyBufferConflict(ValueError):
    code = "dirty_buffer_conflict"


@dataclass(frozen=True)
class WorkspaceToolResult:
    """A serializable result shared by native agent tool adapters."""

    text: str
    is_error: bool = False
    error_code: str = ""
    data: dict[str, Any] = field(default_factory=dict)
    image_data_url: str | None = None


@dataclass
class _FilePublication:
    """Commit receipt, independent of subsequent undo/result bookkeeping."""

    applied: bool = False


class WorkspaceEditConflict(ValueError):
    code = "workspace_edit_conflict"


class AllAgentsStopped(RuntimeError):
    code = ALL_STOPPED


def _require_agents_allowed() -> None:
    if general_stop().active():
        raise AllAgentsStopped(
            "The person stopped all agents: nothing was changed. Reading still works. Only the person lifts the stop, "
            "with the button «Разрешить продолжить» in Screph: tell them and wait. Do not look for another way."
        )


def _clip_text(text: str, *, limit: int) -> str:
    value = str(text or "")
    return (
        value if len(value) <= limit else value[:limit].rstrip() + "\n... [truncated]"
    )


def _is_symlink_or_reparse(path: Path) -> bool:
    try:
        info = path.lstat()
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    attributes = int(getattr(info, "st_file_attributes", 0) or 0)
    reparse_flag = int(getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0) or 0)
    return bool(reparse_flag and attributes & reparse_flag)


def _format_path(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except Exception:
        return path.as_posix()


def _resolve_path(
    root: Path, raw_path: str | Path | None, *, default_to_root: bool = False
) -> Path:
    if raw_path is None or not str(raw_path).strip():
        if default_to_root:
            return root.resolve()
        raise ValueError("path is required")
    candidate = Path(str(raw_path))
    candidate = candidate if candidate.is_absolute() else root / candidate
    workspace = root.resolve()
    try:
        lexical = Path(os.path.abspath(candidate))
        relative = lexical.relative_to(workspace)
    except Exception as exc:
        raise ValueError(
            f"path '{raw_path}' is outside the workspace '{root}'"
        ) from exc
    current = workspace
    for part in relative.parts:
        current /= part
        if _is_symlink_or_reparse(current):
            raise ValueError(f"path '{raw_path}' crosses a symlink or reparse point")
    resolved = lexical.resolve(strict=False)
    try:
        resolved.relative_to(workspace)
    except Exception as exc:
        raise ValueError(
            f"path '{raw_path}' is outside the workspace '{root}'"
        ) from exc
    return resolved


def _read_bounded(path: Path, *, limit: int, label: str,
                  validate_path: Callable[[Path], Path] | None = None) -> bytes:
    if validate_path is not None:
        validate_path(path)
    try:
        if _is_symlink_or_reparse(path):
            raise OSError("reparse point")
        before = path.stat()
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_nlink != 1
            or before.st_size < 0
            or before.st_size > limit
        ):
            raise OSError("not a bounded regular file")
        with path.open("rb") as stream:
            opened = os.fstat(stream.fileno())
            if (not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1
                    or (opened.st_dev, opened.st_ino, opened.st_size)
                    != (before.st_dev, before.st_ino, before.st_size)):
                raise OSError("file changed before reading")
            raw = stream.read(limit + 1)
            after_handle = os.fstat(stream.fileno())
        after_path = path.stat()
    except OSError as exc:
        raise ValueError(
            f"{label} is unavailable, unsafe, or exceeds {limit} bytes"
        ) from exc
    if (
        _is_symlink_or_reparse(path)
        or len(raw) != before.st_size
        or len(raw) > limit
        or after_handle.st_size != before.st_size
        or after_path.st_size != before.st_size
        or after_handle.st_nlink != 1 or after_path.st_nlink != 1
        or (after_path.st_dev, after_path.st_ino) != (before.st_dev, before.st_ino)
    ):
        raise ValueError(f"{label} changed while reading")
    if validate_path is not None:
        validate_path(path)
    return raw


def _read_text(path: Path, *, validate_path: Callable[[Path], Path] | None = None) -> str:
    raw = _read_bounded(path, limit=MAX_TEXT_FILE_BYTES, label=f"file '{path.name}'",
                        validate_path=validate_path)
    if b"\x00" in raw:
        raise ValueError(f"'{path.name}' looks like a binary file")
    return raw.decode("utf-8")


def _retry_staged_operation(temporary, identity, operation, *, before_publish=None, missing_ok=False):
    """Retry sharing denials only for the original staged file, for at most 200ms."""
    deadline = time.monotonic() + 0.2
    for attempt in range(11):
        if before_publish is not None:
            before_publish()
        try:
            current = temporary.lstat()
        except FileNotFoundError:
            if missing_ok:
                return
            raise
        if (current.st_dev, current.st_ino, stat.S_IFMT(current.st_mode)) != identity:
            raise WorkspaceEditConflict("The staged file changed before publication or cleanup.")
        try:
            operation()
            return
        except PermissionError as exc:
            remaining = deadline - time.monotonic()
            if (os.name != "nt" or getattr(exc, "winerror", None) not in (32, 33)
                    or attempt == 10 or remaining <= 0):
                raise
            time.sleep(min(0.02, remaining))


def _write_text(
    path: Path, text: str, *, publication: _FilePublication,
    exclusive: bool, before_publish: Callable[[], None],
) -> None:
    raw = text.encode("utf-8")
    if len(raw) > MAX_TEXT_FILE_BYTES or 0 in raw:
        raise ValueError("File content must be bounded UTF-8 text without NUL bytes")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        mode = stat.S_IMODE(path.stat().st_mode) if path.is_file() else None
    except OSError:
        mode = None
    fd, temporary_text = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    temporary = Path(temporary_text)
    created = os.fstat(fd)
    identity = created.st_dev, created.st_ino, stat.S_IFMT(created.st_mode)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        if exclusive:
            # Like editor Save As: never clobber a newly appeared destination.
            _retry_staged_operation(temporary, identity, lambda: os.link(temporary, path),
                                    before_publish=before_publish)
            publication.applied = True
        else:
            _retry_staged_operation(temporary, identity, lambda: os.replace(temporary, path),
                                    before_publish=before_publish)
            publication.applied = True
        if mode is not None:
            try:
                path.chmod(mode)
            except OSError:
                pass
    finally:
        _retry_staged_operation(temporary, identity, temporary.unlink, missing_ok=True)


def _render_numbered(text: str, *, start_line: int = 1) -> tuple[str, bool]:
    lines = str(text or "").splitlines()
    if not lines:
        return "[empty file]", False
    width = max(2, len(str(start_line + len(lines) - 1)))
    rendered = "\n".join(
        f"{number:>{width}}: {line}"
        for number, line in enumerate(lines, start=start_line)
    )
    return (
        _clip_text(rendered, limit=MAX_FILE_VIEW_CHARS),
        len(rendered) > MAX_FILE_VIEW_CHARS,
    )


def _iter_entries(
    root: Path, *, max_depth: int, include_hidden: bool, glob_pattern: str | None = None
) -> Iterable[Path]:
    def visit(current: Path, depth: int) -> Iterable[Path]:
        if depth > max_depth:
            return ()
        try:
            children = sorted(current.iterdir(), key=lambda item: item.name.lower())
        except OSError:
            return ()
        found: list[Path] = []
        for child in children:
            if (
                not include_hidden and child.name.startswith(".")
            ) or _is_symlink_or_reparse(child):
                continue
            if child.is_dir() and child.name in SKIP_DIR_NAMES:
                continue
            found.append(child)
            if child.is_dir() and depth < max_depth:
                found.extend(visit(child, depth + 1))
        return tuple(found)

    for entry in visit(root, 1):
        relative = entry.relative_to(root).as_posix()
        if not glob_pattern or fnmatch.fnmatch(relative, glob_pattern):
            yield entry


def _summary(path: Path, root: Path) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "path": _format_path(path, root),
        "name": path.name,
        "kind": "dir" if path.is_dir() else "file",
        "exists": path.exists(),
    }
    try:
        value = path.stat()
    except OSError:
        return payload
    payload.update(size_bytes=int(value.st_size), mtime=float(value.st_mtime))
    return payload


class WorkspaceToolService:
    """Execute constrained workspace requests from an SDK-neutral dictionary.

    ``tool`` must be ``file``, ``search``, ``workspace``, or ``command``.  The
    rest of the fields intentionally match the legacy native tool actions.
    """

    def __init__(
        self,
        *,
        workspace_root: Path,
        write_policy: WritePolicyEvaluator | None = None,
        dirty_buffer_guards: Sequence[Mapping[str, Any]] | None = None,
        should_stop: Callable[[], bool] | None = None,
        owner_reserved_roots: Sequence[Path | str] = (),
    ) -> None:
        self.workspace_root = Path(workspace_root).resolve()
        self.write_policy = write_policy
        if write_policy is not None and self.workspace_root != write_policy.workspace_root:
            raise WritePolicyViolation('workspace tools and task policy must share the same root')
        self._should_stop = should_stop
        self._owner_reserved_roots = tuple(Path(root).resolve() for root in owner_reserved_roots)
        self._dirty_paths = {
            self._resolve_file_path(str(item.get("workspace_path") or "")): dict(item)
            for item in (dirty_buffer_guards or ())
            if str(item.get("workspace_path") or "").strip()
        }
        self._undo_stack: dict[str, list[tuple[str | None, bytes]]] = {}

    def _resolve_file_path(self, raw_path: str | Path) -> Path:
        """File tools may access exact owner project files; other tools keep their workspace scope."""
        if '..' in str(raw_path).replace('\\', '/').split('/'):
            raise WritePolicyViolation('parent path segments are forbidden')
        if self.write_policy is not None:
            self.write_policy.assert_workspace_current()
        candidate = Path(raw_path)
        lexical = candidate if candidate.is_absolute() else self.workspace_root / candidate
        if (self.write_policy is not None
                and lexical in (*self.write_policy.project_files, *self.write_policy.read_files)):
            return self.write_policy.resolve_read_file(lexical)
        if candidate.is_absolute() and not candidate.is_relative_to(self.workspace_root):
            if self.write_policy is None:
                raise WritePolicyViolation('external file access requires an owner project_files/read_files grant')
            return self.write_policy.resolve_read_file(candidate)
        return _resolve_path(self.workspace_root, raw_path)

    def execute(self, request: Mapping[str, Any]) -> WorkspaceToolResult:
        payload = dict(request)
        tool = str(payload.pop("tool", "file") or "file")
        try:
            if tool == "file":
                return self._file(payload)
            if tool == "search":
                return self._search(payload)
            if tool == "workspace":
                return self._workspace(payload)
            if tool == "command":
                return self._command(payload)
            raise ValueError(f"Unsupported workspace tool: {tool}")
        except (
            WritePolicyViolation,
            WorkspaceEditConflict,
            DirtyBufferConflict,
            EditorFileOperationError,
            AllAgentsStopped,
        ) as exc:
            return WorkspaceToolResult(
                str(exc),
                is_error=True,
                error_code=exc.code,
                data=self._error_data(tool, payload),
            )
        except Exception as exc:
            return WorkspaceToolResult(
                str(exc), is_error=True, data=self._error_data(tool, payload)
            )

    def _error_data(self, tool: str, request: Mapping[str, Any]) -> dict[str, Any]:
        if tool == "search":
            return {
                "pattern": str(request.get("pattern") or ""),
                "search_path": str(request.get("path") or "."),
                "include_pattern": str(request.get("include") or "").strip() or None,
            }
        if tool == "workspace":
            return {
                "command": str(request.get("command") or ""),
                "workspace_root": str(self.workspace_root),
                "path": str(request.get("path") or "."),
            }
        if tool == "command":
            return {
                "command": str(request.get("command") or ""),
                "cwd": str(request.get("cwd") or ""),
                "shell": "",
            }
        return {
            "command": str(request.get("command") or ""),
            "path": str(request.get("path") or ""),
            "mutation_applied": False,
        }

    def _file(self, request: Mapping[str, Any]) -> WorkspaceToolResult:
        command, raw_path = str(request.get("command") or ""), str(
            request.get("path") or ""
        )
        if command not in {"view", "create", "str_replace", "insert", "undo_edit"}:
            raise ValueError(f"Unsupported command: {command}")
        if self.write_policy is not None and command != "view":
            candidate = Path(raw_path)
            self.write_policy.assert_write_allowed(
                raw_path=raw_path,
                resolved_path=(
                    candidate
                    if candidate.is_absolute()
                    else self.workspace_root / candidate
                ),
            )
        path = self._resolve_file_path(raw_path)
        if command != "view" and any(path == root or root in path.parents for root in self._owner_reserved_roots):
            raise ValueError("The action request store is owned by Screph and cannot be edited by workspace tools")
        if command != "view" and path in self._dirty_paths:
            guard = self._dirty_paths[path]
            staged = str(guard.get("staged_snapshot_path") or "").strip()
            hint = f" Read the staged Monaco snapshot at '{staged}'." if staged else ""
            raise DirtyBufferConflict(
                "A Monaco tab has unsaved changes; direct mutation "
                f"of '{_format_path(path, self.workspace_root)}' is blocked.{hint} Use screph_request_action to ask the user or Screph to save/discard the buffer, then continue in the same conversation."
            )
        if command == "view":
            return self._view(path, request)
        with editor_write_guard(path) as dirty:
            if dirty:
                raise DirtyBufferConflict(
                    "The editor acquired unsaved changes during this request; current buffer and disk file are preserved."
                )
            return {
                "create": self._create,
                "str_replace": self._replace,
                "insert": self._insert,
                "undo_edit": self._undo,
            }[command](path, request)

    def _file_data(self, command: str, path: Path, **values: Any) -> dict[str, Any]:
        return {
            "command": command,
            "path": _format_path(path, self.workspace_root),
            **values,
        }

    def _view(self, path: Path, request: Mapping[str, Any]) -> WorkspaceToolResult:
        if not path.exists():
            raise FileNotFoundError(
                f"'{_format_path(path, self.workspace_root)}' not found"
            )
        data = self._file_data("view", path, prev_exist=True)
        if path.is_dir():
            entries = list(_iter_entries(path, max_depth=2, include_hidden=False))[
                :MAX_DIRECTORY_ENTRIES
            ]
            text = (
                f"Directory '{_format_path(path, self.workspace_root)}' is empty."
                if not entries
                else "\n".join(
                    _format_path(item, self.workspace_root)
                    + ("/" if item.is_dir() else "")
                    for item in entries
                )
            )
            return WorkspaceToolResult(text, data=data)
        if path.suffix.lower() in IMAGE_EXTENSIONS:
            raw = _read_bounded(
                path, limit=MAX_IMAGE_VIEW_BYTES, label=f"image '{path.name}'",
                validate_path=self._resolve_file_path,
            )
            mime_type = mimetypes.guess_type(str(path))[0] or "image/png"
            data_url = f"data:{mime_type};base64," + base64.b64encode(raw).decode(
                "ascii"
            )
            return WorkspaceToolResult(
                f"Image '{data['path']}' is available for visual inspection.",
                data=data,
                image_data_url=data_url,
            )
        content = _read_text(path, validate_path=self._resolve_file_path)
        lines = content.splitlines()
        start, end = 1, len(lines) or 1
        view_range = request.get("view_range")
        if view_range:
            if not isinstance(view_range, Sequence) or len(view_range) != 2:
                raise ValueError("view_range must contain exactly two integers")
            start = max(1, int(view_range[0] or 1))
            requested_end = int(view_range[1] or -1)
            end = len(lines) if requested_end < 0 else max(start, requested_end)
        text, truncated = _render_numbered(
            "\n".join(lines[start - 1 : end]), start_line=start
        )
        return WorkspaceToolResult(
            text,
            data=self._file_data(
                "view", path, prev_exist=True, old_content=content, truncated=truncated
            ),
        )

    def _push_undo(self, path: Path, previous: str | None, expected: bytes) -> None:
        stack = self._undo_stack.setdefault(str(path), [])
        stack.append((previous, expected))
        if len(stack) > 20:
            del stack[:-20]

    def _apply_mutation(
        self, command: str, path: Path, *, previous: str | None,
        updated: str | None, message: str,
    ) -> WorkspaceToolResult:
        # Prepare the exact before/after receipt before performing any write.
        data = self._file_data(
            command, path, prev_exist=previous is not None, old_content=previous,
            new_content=updated, mutation_applied=False,
        )
        before = previous.encode("utf-8") if previous is not None else None
        publication = _FilePublication()

        def check_before_publish() -> None:
            _require_agents_allowed()
            self._resolve_file_path(path)
            if self.write_policy is not None:
                raw = path.relative_to(self.workspace_root) if path.is_relative_to(self.workspace_root) else path
                self.write_policy.assert_write_allowed(raw_path=raw, resolved_path=path)
            if self._should_stop is not None and self._should_stop():
                raise RuntimeError("File operation cancelled before publication")
            if before is None:
                matches = not os.path.lexists(path)
            else:
                matches = path.is_file() and _read_bounded(
                    path, limit=MAX_TEXT_FILE_BYTES, label="mutation baseline",
                    validate_path=self._resolve_file_path,
                ) == before
            if not matches:
                raise WorkspaceEditConflict(
                    "File changed before publication; current content preserved."
                )

        try:
            if updated is None:
                check_before_publish()
                path.unlink()
                publication.applied = True
            else:
                _write_text(
                    path, updated, publication=publication,
                    exclusive=previous is None, before_publish=check_before_publish,
                )
            if command == "undo_edit":
                self._undo_stack[str(path)].pop()
            else:
                self._push_undo(path, previous, updated.encode("utf-8"))
        except Exception as exc:
            if not publication.applied:
                raise
            # A failed follow-up must not erase a committed write from recovery.
            # Its local undo stack is now uncertain; the request receipt is not.
            self._undo_stack.pop(str(path), None)
            data["mutation_applied"] = True
            return WorkspaceToolResult(
                f"File mutation was applied, but follow-up failed: {exc}. "
                "Do not blindly repeat the mutation; inspect the file or recover the request.",
                is_error=True, error_code="workspace_post_commit_failed", data=data,
            )
        data["mutation_applied"] = True
        return WorkspaceToolResult(message, data=data)

    def _create(self, path: Path, request: Mapping[str, Any]) -> WorkspaceToolResult:
        if path.exists() and path.is_dir():
            raise IsADirectoryError(
                f"'{_format_path(path, self.workspace_root)}' is a directory"
            )
        if path.exists():
            raise FileExistsError(
                f"'{_format_path(path, self.workspace_root)}' already exists"
            )
        text = str(request.get("file_text") or "")
        return self._apply_mutation(
            "create", path, previous=None, updated=text,
            message=f"Created {_format_path(path, self.workspace_root)}",
        )

    def _replace(self, path: Path, request: Mapping[str, Any]) -> WorkspaceToolResult:
        if not path.exists():
            raise FileNotFoundError(
                f"'{_format_path(path, self.workspace_root)}' not found"
            )
        old = request.get("old_str")
        if old is None:
            raise ValueError("old_str is required for str_replace")
        source = _read_text(path, validate_path=self._resolve_file_path)
        occurrences = source.count(str(old))
        if occurrences != 1:
            raise ValueError(
                f"old_str must match exactly once; found {occurrences} occurrence(s)"
            )
        updated = source.replace(str(old), str(request.get("new_str") or ""), 1)
        return self._apply_mutation(
            "str_replace", path, previous=source, updated=updated,
            message=f"Updated {_format_path(path, self.workspace_root)} via exact replacement.",
        )

    def _insert(self, path: Path, request: Mapping[str, Any]) -> WorkspaceToolResult:
        if not path.exists():
            raise FileNotFoundError(
                f"'{_format_path(path, self.workspace_root)}' not found"
            )
        if request.get("insert_line") is None:
            raise ValueError("insert_line is required for insert")
        source = _read_text(path, validate_path=self._resolve_file_path)
        line = int(request["insert_line"])
        lines = source.splitlines(keepends=True)
        lines[max(0, min(len(lines), line)) : max(0, min(len(lines), line))] = [
            str(request.get("new_str") or "")
        ]
        updated = "".join(lines)
        return self._apply_mutation(
            "insert", path, previous=source, updated=updated,
            message=f"Inserted text into {_format_path(path, self.workspace_root)} after line {line}.",
        )

    def _undo(self, path: Path, request: Mapping[str, Any]) -> WorkspaceToolResult:
        stack = self._undo_stack.get(str(path)) or []
        if not stack:
            raise ValueError(
                f"No previous edit state stored for '{_format_path(path, self.workspace_root)}'"
            )
        previous, expected = stack[-1]
        current = (
            _read_bounded(path, limit=MAX_TEXT_FILE_BYTES, label="undo baseline",
                          validate_path=self._resolve_file_path)
            if path.is_file() else None
        )
        if current != expected:
            return WorkspaceToolResult(
                "Undo conflict: the file changed after the recorded edit; current content preserved.",
                is_error=True,
                error_code="workspace_edit_conflict",
                data=self._file_data("undo_edit", path, mutation_applied=False),
            )
        message = (
            f"Removed {_format_path(path, self.workspace_root)} by undo."
            if previous is None else
            f"Restored previous content for {_format_path(path, self.workspace_root)}."
        )
        return self._apply_mutation(
            "undo_edit", path, previous=current.decode("utf-8"),
            updated=previous, message=message,
        )

    def _search(self, request: Mapping[str, Any]) -> WorkspaceToolResult:
        from .workspace_search import search_workspace
        pattern = str(request.get("pattern") or "")
        include = str(request.get("include") or "").strip() or None
        root = _resolve_path(self.workspace_root, request.get("path"), default_to_root=True)
        limit = min(MAX_SEARCH_RESULTS, max(1, int(request.get("max_results") or 60)))
        result = search_workspace(
            workspace=self.workspace_root, target=root, pattern=pattern, include=include,
            case_sensitive=bool(request.get("case_sensitive", False)), limit=limit,
            output_limit=MAX_SEARCH_OUTPUT_CHARS - 2048, should_stop=self._should_stop,
            validate_path=lambda path: _resolve_path(self.workspace_root, path),
        )
        lines = [f"search_backend: {result.backend}" +
                 (f" ({result.fallback_reason})" if result.fallback_reason else "")]
        if result.error:
            lines.append(f"{result.error_code}: {result.error}")
        lines.extend(f"{item['path']}:{item['line']}: {item['text']}" for item in result.matches)
        if not result.error and not result.matches:
            lines.append("Matches exceed the output budget; narrow the search." if result.truncated else "No matches found.")
        if result.truncated:
            lines.append(f"... [truncated: {result.stop_reason or 'preview'}]")
        if result.error and result.matches:
            lines.append("Partial matches only; search did not complete.")
        text = "\n".join(lines)
        result.truncated |= len(text) > MAX_SEARCH_OUTPUT_CHARS
        return WorkspaceToolResult(
            _clip_text(text, limit=MAX_SEARCH_OUTPUT_CHARS), is_error=bool(result.error_code),
            error_code=result.error_code,
            data={"pattern": pattern, "search_path": _format_path(root, self.workspace_root),
                  "include_pattern": include, **result.data()},
        )

    def _workspace(self, request: Mapping[str, Any]) -> WorkspaceToolResult:
        command = str(request.get("command") or "")
        if command not in {"summary", "list", "tree", "stat"}:
            raise ValueError(f"Unsupported command: {command}")
        target = _resolve_path(
            self.workspace_root, request.get("path"), default_to_root=True
        )
        stats = _summary(target, self.workspace_root)
        path = _format_path(target, self.workspace_root)
        if command == "stat" or target.is_file():
            return WorkspaceToolResult(
                json.dumps(stats, ensure_ascii=False, indent=2),
                data={
                    "command": command,
                    "workspace_root": str(self.workspace_root),
                    "path": path,
                    "stats": stats,
                },
            )
        if not target.exists():
            raise FileNotFoundError(f"'{path}' not found")
        depth = 1 if command == "list" else max(1, int(request.get("depth") or 0))
        entries = list(
            _iter_entries(
                target,
                max_depth=depth,
                include_hidden=bool(request.get("include_hidden", False)),
                glob_pattern=str(request.get("glob") or "").strip() or None,
            )
        )
        limit = min(
            MAX_DIRECTORY_ENTRIES, max(1, int(request.get("max_entries") or 80))
        )
        visible = [_summary(item, self.workspace_root) for item in entries[:limit]]
        if command == "summary":
            stats.update(
                listed_dirs=sum(item.get("kind") == "dir" for item in visible),
                listed_files=sum(item.get("kind") == "file" for item in visible),
                depth=depth,
            )
        text = (
            "\n".join(
                item["path"] + ("/" if item.get("kind") == "dir" else "")
                for item in visible
            )
            or "[no entries]"
        )
        return WorkspaceToolResult(
            text,
            data={
                "command": command,
                "workspace_root": str(self.workspace_root),
                "path": path,
                "entries": visible,
                "truncated": len(entries) > limit,
                "stats": stats,
            },
        )

    def _command(self, request: Mapping[str, Any]) -> WorkspaceToolResult:
        _require_agents_allowed()
        cwd = _resolve_path(
            self.workspace_root, request.get("cwd"), default_to_root=True
        )
        raw = str(request.get("command") or "")
        timeout_seconds = float(
            request.get("timeout_seconds") or DEFAULT_COMMAND_TIMEOUT_SECONDS
        )
        execution = run_workspace_command(
            workspace_root=self.workspace_root,
            cwd=cwd,
            command=raw,
            timeout_seconds=timeout_seconds,
            should_stop=self._should_stop,
        )
        if execution is None:
            return self._cancelled_command_result(cwd=cwd, raw=raw)
        receipt = execution.receipt
        shell = execution.shell
        exit_code = int(receipt.exit_code)
        stdout = receipt.stdout_tail
        stderr = receipt.stderr_tail
        timed_out = receipt.state.value == "timed_out"
        cancelled = execution.cancelled
        duration = receipt.duration_ms
        parts = [
            f"shell: {shell}",
            f"cwd: {_format_path(cwd, self.workspace_root)}",
            f"exit_code: {exit_code}",
        ]
        if timed_out:
            parts.append("timed_out: true")
        if cancelled:
            parts.append("cancelled: true")
        if stdout.strip():
            parts.extend(["", "stdout:", stdout.rstrip()])
        if stderr.strip():
            parts.extend(["", "stderr:", stderr.rstrip()])
        return WorkspaceToolResult(
            _clip_text("\n".join(parts).strip(), limit=MAX_COMMAND_OUTPUT_CHARS),
            is_error=bool(exit_code) or timed_out or cancelled,
            error_code="command_cancelled" if cancelled else "",
            data={
                "command": raw,
                "cwd": _format_path(cwd, self.workspace_root),
                "shell": shell,
                "exit_code": exit_code,
                "timed_out": timed_out,
                "duration_ms": duration,
                "stdout": stdout,
                "stderr": stderr,
                "cancelled": cancelled,
                "process_tree_cleanup": receipt.process_tree_cleanup,
                "process_tree_cleanup_error": receipt.process_tree_cleanup_error,
            },
        )

    def _cancelled_command_result(self, *, cwd: Path, raw: str) -> WorkspaceToolResult:
        return WorkspaceToolResult(
            "shell: unavailable\n"
            f"cwd: {_format_path(cwd, self.workspace_root)}\n"
            "cancelled: true",
            is_error=True,
            error_code="command_cancelled",
            data={
                "command": raw,
                "cwd": _format_path(cwd, self.workspace_root),
                "shell": "",
                "exit_code": -1,
                "timed_out": False,
                "duration_ms": 0,
                "stdout": "",
                "stderr": "",
                "cancelled": True,
                "process_tree_cleanup": "not_started",
                "process_tree_cleanup_error": "",
            },
        )


__all__ = ["DirtyBufferConflict", "WorkspaceToolResult", "WorkspaceToolService"]
