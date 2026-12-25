"""Task-scoped file authority: workspace policy and exact owner read/write grants."""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Mapping, Sequence


_WINDOWS_REPARSE_POINT = 0x0400
_HOST_PROTECTED_PATTERNS = (
    ".git/**",
    ".screph/**",
    "screph_agent_handoff/**",
    "**/agent_handoff/**",
    "**/agent_documents/**",
    "**/cv_code/**",
)


class WritePolicyViolation(ValueError):
    """A requested host mutation is outside the immutable task policy."""

    code = "write_policy_violation"


def _normalized_relative(value: str) -> str:
    normalized = str(value or "").replace("\\", "/").strip("/")
    while "//" in normalized:
        normalized = normalized.replace("//", "/")
    return normalized.casefold() if os.name == "nt" else normalized


def _matches_policy_pattern(relative_path: str, pattern: str) -> bool:
    relative = _normalized_relative(relative_path)
    candidate = _normalized_relative(pattern)
    if not relative or not candidate:
        return False
    # A file name may hold square brackets; as a wildcard it would not match itself.
    if relative == candidate:
        return True

    if candidate.startswith("**/") and candidate.endswith("/**"):
        segment = candidate[3:-3].strip("/")
        parts = relative.split("/")
        segment_parts = segment.split("/")
        width = len(segment_parts)
        return any(
            parts[index : index + width] == segment_parts
            for index in range(0, len(parts) - width + 1)
        )

    if candidate.endswith("/**"):
        prefix = candidate[:-3].rstrip("/")
        return relative == prefix or relative.startswith(prefix + "/")

    if candidate.startswith("**/"):
        suffix = candidate[3:]
        return relative == suffix or relative.endswith("/" + suffix)

    if "*" not in candidate and "?" not in candidate and "[" not in candidate:
        return False

    # Task policies currently use exact paths and subtree patterns. Keep the
    # remaining wildcard surface deliberately small and segment-local.
    relative_parts = relative.split("/")
    pattern_parts = candidate.split("/")
    if len(relative_parts) != len(pattern_parts):
        return False
    from fnmatch import fnmatchcase

    return all(
        fnmatchcase(relative_part, pattern_part)
        for relative_part, pattern_part in zip(relative_parts, pattern_parts)
    )


def _is_reparse_or_symlink(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        file_attributes = int(
            getattr(path.lstat(), "st_file_attributes", 0) or 0
        )
        return bool(file_attributes & _WINDOWS_REPARSE_POINT)
    except FileNotFoundError:
        return False


@dataclass(frozen=True)
class WritePolicyEvaluator:
    workspace_root: Path
    allow: tuple[str, ...]
    deny: tuple[str, ...]
    project_files: tuple[Path, ...] = ()
    read_files: tuple[Path, ...] = ()
    _directory_identities: tuple[tuple[Path, int, int], ...] = ()

    @classmethod
    def from_payload(
        cls,
        *,
        workspace_root: Path,
        write_policy: Mapping[str, Any],
    ) -> "WritePolicyEvaluator":
        roots = tuple(str(value) for value in write_policy.get("roots") or ())
        if roots != ("workspace://",):
            raise WritePolicyViolation(
                "task write policy must declare exactly the workspace:// root"
            )
        allow = cls._patterns(write_policy.get("allow"), field="allow")
        deny = cls._patterns(write_policy.get("deny"), field="deny")
        if not allow:
            raise WritePolicyViolation("task write policy has no allowed paths")
        raw_workspace = Path(workspace_root).absolute()
        if '..' in raw_workspace.parts:
            raise WritePolicyViolation('parent path segments are forbidden')
        directories: dict[Path, tuple[int, int]] = {}
        cls._capture_directories(raw_workspace, directories)
        files = cls._file_grant(write_policy.get('project_files', ()),
                                field='project_files', directories=directories)
        read_files = cls._file_grant(write_policy.get('read_files', ()),
                                     field='read_files', directories=directories)
        return cls(
            workspace_root=raw_workspace,
            allow=allow,
            deny=deny,
            project_files=files,
            read_files=read_files,
            _directory_identities=tuple((path, *identity) for path, identity in directories.items()),
        )

    @classmethod
    def _file_grant(cls, raw_files: Any, *, field: str,
                    directories: dict[Path, tuple[int, int]]) -> tuple[Path, ...]:
        if not isinstance(raw_files, Sequence) or isinstance(raw_files, (str, bytes)):
            raise WritePolicyViolation(f'write policy {field} must be an array')
        files: list[Path] = []
        for value in raw_files:
            if not isinstance(value, str) or not value or not Path(value).is_absolute():
                raise WritePolicyViolation(f'{field} must contain exact absolute file paths')
            path = Path(value)
            if '..' in path.parts:
                raise WritePolicyViolation('parent path segments are forbidden')
            cls._capture_directories(path.parent, directories)
            cls._assert_regular_project_file(path)
            if path not in files:
                files.append(path)
        return tuple(files)

    @staticmethod
    def _capture_directories(directory: Path, identities: dict[Path, tuple[int, int]]) -> None:
        for path in reversed((directory, *directory.parents)):
            if path in identities:
                continue
            try:
                info = path.lstat()
                if (_is_reparse_or_symlink(path) or not stat.S_ISDIR(info.st_mode)):
                    raise WritePolicyViolation('file policy root crosses a symlink, reparse point or non-directory')
                identities[path] = info.st_dev, info.st_ino
            except OSError as error:
                raise WritePolicyViolation('file policy directory is unavailable') from error

    @staticmethod
    def _assert_regular_project_file(path: Path) -> None:
        try:
            info = path.lstat()
            if (_is_reparse_or_symlink(path) or not stat.S_ISREG(info.st_mode)
                    or info.st_nlink != 1):
                raise WritePolicyViolation('project file must be a single-link regular file without reparse points')
        except OSError as error:
            raise WritePolicyViolation('project file is unavailable') from error

    def _assert_directory_identity(self, directory: Path) -> None:
        expected = {path: (device, inode) for path, device, inode in self._directory_identities}
        for path in (directory, *directory.parents):
            try:
                info = path.lstat()
                if (_is_reparse_or_symlink(path) or not stat.S_ISDIR(info.st_mode)
                        or expected.get(path) != (info.st_dev, info.st_ino)):
                    raise WritePolicyViolation('file policy directory identity changed')
            except OSError as error:
                raise WritePolicyViolation('file policy directory is unavailable') from error

    def assert_workspace_current(self) -> None:
        """The task stays bound to the captured directory, not its replacement."""
        self._assert_directory_identity(self.workspace_root)

    def resolve_project_file(self, raw_path: str | Path) -> Path:
        """Resolve exact mutable project membership, never a read-only grant.

        Mutation callers must additionally apply assert_write_allowed so explicit
        task denies retain priority. File bytes may change; parent identities may not.
        """
        return self._resolve_granted_file(raw_path, self.project_files, 'project_files')

    def resolve_read_file(self, raw_path: str | Path) -> Path:
        """Read owner-selected project files or immutable guides/inputs.

        read_files grants no writes and no adjacent file or directory authority;
        the owner supplies it from verified source references before dispatch.
        """
        return self._resolve_granted_file(raw_path, self.project_files + self.read_files,
                                          'project_files/read_files')

    def _resolve_granted_file(self, raw_path: str | Path, files: tuple[Path, ...], field: str) -> Path:
        path = Path(raw_path)
        if not path.is_absolute() or '..' in path.parts or path not in files:
            raise WritePolicyViolation(f'absolute file path requires an exact task {field} grant; otherwise use a workspace-relative path')
        self.assert_workspace_current()
        self._assert_directory_identity(path.parent)
        self._assert_regular_project_file(path)
        return path

    @staticmethod
    def _patterns(value: Any, *, field: str) -> tuple[str, ...]:
        if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
            raise WritePolicyViolation(f"write policy {field} must be an array")
        result: list[str] = []
        for raw_pattern in value:
            pattern = str(raw_pattern or "").replace("\\", "/").strip()
            if (
                not pattern
                or pattern.startswith("/")
                or PureWindowsPath(pattern).drive
                or ".." in Path(pattern).parts
            ):
                raise WritePolicyViolation(
                    f"write policy {field} contains a non-portable pattern"
                )
            result.append(pattern)
        return tuple(result)

    def assert_write_allowed(
        self,
        *,
        raw_path: str | Path,
        resolved_path: Path,
    ) -> str:
        raw_text = str(raw_path or "").strip()
        if not raw_text:
            raise WritePolicyViolation("write path is required")
        portable = raw_text.replace("\\", "/")
        raw = PurePosixPath(portable)
        if raw.is_absolute() or PureWindowsPath(raw_text).drive:
            original = self.resolve_project_file(raw_text)
            if Path(resolved_path).absolute() != original:
                raise WritePolicyViolation('resolved project file does not match the requested exact path')
            try:
                relative = original.relative_to(self.workspace_root).as_posix()
            except ValueError:
                # The owner grants exact mutable project files, never a root.
                # Explicit task denies still take precedence over that grant.
                suffixes = [Path(*original.parts[index:]).as_posix()
                            for index in range(1, len(original.parts))]
                if any(_matches_policy_pattern(suffix, pattern)
                       for suffix in suffixes for pattern in self.deny):
                    raise WritePolicyViolation('project file is denied by task policy')
                return original.as_posix()
            return self.assert_write_allowed(raw_path=relative, resolved_path=original)
        if ".." in raw.parts:
            raise WritePolicyViolation("parent path segments are forbidden")
        lexical_parts = tuple(part for part in raw.parts if part not in {"", "."})
        if not lexical_parts:
            raise WritePolicyViolation("workspace root cannot be mutated")

        self.assert_workspace_current()
        workspace = self.workspace_root
        lexical_target = workspace.joinpath(*lexical_parts)
        current = workspace
        if _is_reparse_or_symlink(current):
            raise WritePolicyViolation("workspace root is a symlink or reparse point")
        for part in lexical_parts:
            current = current / part
            if _is_reparse_or_symlink(current):
                raise WritePolicyViolation(
                    "write target crosses a symlink or reparse point: "
                    + "/".join(lexical_parts)
                )
        target = Path(resolved_path).resolve(strict=False)
        if os.path.normcase(str(lexical_target.resolve(strict=False))) != (
            os.path.normcase(str(target))
        ):
            raise WritePolicyViolation(
                "resolved write target does not match the requested path"
            )
        try:
            relative = target.relative_to(workspace).as_posix()
        except ValueError as exc:
            raise WritePolicyViolation("write target escapes the workspace") from exc
        if not relative or relative == ".":
            raise WritePolicyViolation("workspace root cannot be mutated")

        if lexical_target in self.read_files and lexical_target not in self.project_files:
            raise WritePolicyViolation(f'file is a read-only task input: {relative}')
        if any(_matches_policy_pattern(relative, pattern) for pattern in self.deny):
            raise WritePolicyViolation(
                f"write target is denied by task policy: {relative}"
            )
        if lexical_target in self.project_files:
            self.resolve_project_file(lexical_target)
            return relative
        if any(_matches_policy_pattern(relative, pattern) for pattern in _HOST_PROTECTED_PATTERNS):
            raise WritePolicyViolation(f"write target is protected by the host: {relative}")
        if not any(
            _matches_policy_pattern(relative, pattern) for pattern in self.allow
        ):
            raise WritePolicyViolation(
                f"write target is outside task allow-list: {relative}"
            )
        return relative


__all__ = ["WritePolicyEvaluator", "WritePolicyViolation"]
