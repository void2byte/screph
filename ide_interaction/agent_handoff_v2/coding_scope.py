"""Explicit, live host authority for an existing code workspace.

This object is issued by the host entry point. Model tool arguments and restored
history never reconstruct it; the immutable task receives only its file policy.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath

from .write_policy import WritePolicyEvaluator


def _portable_file(
    value: object, *, field_name: str, forbidden: str = '*?[]<>"|',
) -> str:
    if not isinstance(value, str) or not value or len(value) > 512:
        raise ValueError(f"coding scope {field_name} must be a bounded relative path")
    parts = value.split("/")
    if (value != value.strip() or "\\" in value or ":" in value
            or PurePosixPath(value).is_absolute() or PureWindowsPath(value).drive
            or any(part in {"", ".", ".."} for part in parts)
            or any(char in value for char in forbidden)
            or any(ord(char) < 32 for char in value)
            or any(part.endswith((".", " ")) for part in parts)):
        raise ValueError(f"coding scope {field_name} must be portable and workspace-relative")
    reserved = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                *(f"LPT{i}" for i in range(1, 10))}
    if any(part.split(".", 1)[0].upper() in reserved for part in parts):
        raise ValueError(f"coding scope {field_name} contains a reserved filename")
    return value


@dataclass(frozen=True)
class CodingScope:
    workspace: Path
    primary_file: str
    write_allow_patterns: tuple[str, ...]
    _workspace_identity: tuple[int, int] = field(init=False, repr=False)
    _authority_root: Path | None = field(init=False, default=None, repr=False)
    _authority_root_identity: tuple[int, int] | None = field(init=False, default=None, repr=False)

    def __post_init__(self) -> None:
        from screen_selector.selector.persistence.project_location import safe_project_path

        raw_workspace = Path(self.workspace)
        if not raw_workspace.is_absolute():
            raise ValueError("coding scope workspace must be absolute")
        workspace = safe_project_path(raw_workspace)
        if not workspace.is_dir():
            raise ValueError("coding scope workspace must be an existing directory")
        _portable_file(self.primary_file, field_name="primary_file")
        patterns = self.write_allow_patterns
        if (not isinstance(patterns, tuple) or not 1 <= len(patterns) <= 64
                or any(not isinstance(pattern, str) for pattern in patterns)
                or len(set(patterns)) != len(patterns)):
            raise ValueError("coding scope must declare 1..64 unique write patterns")
        for pattern in patterns:
            if not isinstance(pattern, str) or len(pattern) > 512:
                raise ValueError("coding scope write patterns must be bounded strings")
            literal = pattern[:-3] if pattern.endswith("/**") else pattern
            _portable_file(literal, field_name="write_allow_patterns")
            safe_project_path(workspace / literal)
        primary_path = safe_project_path(workspace / self.primary_file)
        if primary_path.exists() and not primary_path.is_file():
            raise ValueError("coding scope primary_file must identify a file")
        object.__setattr__(self, "workspace", workspace)
        info = workspace.stat()
        object.__setattr__(self, "_workspace_identity", (info.st_dev, info.st_ino))
        self.assert_write_allowed(self.primary_file)

    @classmethod
    def from_payload(cls, payload: Mapping[str, object], *,
                     authority_root: Path | None = None) -> "CodingScope":
        if not isinstance(payload, Mapping) or set(payload) != {
            "workspace", "primary_file", "write_allow_patterns",
        }:
            raise ValueError("coding scope requires exactly workspace, primary_file, write_allow_patterns")
        raw_workspace = payload["workspace"]
        patterns = payload["write_allow_patterns"]
        if (not isinstance(raw_workspace, str) or not raw_workspace
                or len(raw_workspace) > 32768 or raw_workspace != raw_workspace.strip()):
            raise ValueError("coding scope workspace must be a path string")
        if not isinstance(patterns, Sequence) or isinstance(patterns, (str, bytes)):
            raise ValueError("coding scope write_allow_patterns must be an array")
        scope = cls(Path(raw_workspace), payload["primary_file"], tuple(patterns))
        if authority_root is not None:
            from screen_selector.selector.persistence.project_location import safe_project_path
            root = safe_project_path(authority_root)
            if not root.is_dir() or not scope.workspace.is_relative_to(root):
                raise ValueError("coding scope workspace escapes host authority root")
            info = root.stat()
            object.__setattr__(scope, "_authority_root", root)
            object.__setattr__(scope, "_authority_root_identity", (info.st_dev, info.st_ino))
        return scope

    def assert_write_allowed(self, relative_path: str) -> str:
        return WritePolicyEvaluator.from_payload(
            workspace_root=self.workspace,
            write_policy={"roots": ("workspace://",), "allow": self.write_allow_patterns, "deny": ()},
        ).assert_write_allowed(raw_path=relative_path, resolved_path=self.workspace / relative_path)

    def revalidate(self) -> None:
        """Reject a replaced directory or newly introduced link before dispatch."""
        if self._authority_root is not None:
            from screen_selector.selector.persistence.project_location import safe_project_path
            root = safe_project_path(self._authority_root)
            info = root.stat()
            if (not root.is_dir() or not self.workspace.is_relative_to(root)
                    or (info.st_dev, info.st_ino) != self._authority_root_identity):
                raise ValueError("coding scope host authority root identity changed")
        fresh = type(self)(self.workspace, self.primary_file, self.write_allow_patterns)
        if fresh._workspace_identity != self._workspace_identity:
            raise ValueError("coding scope workspace identity changed")

    def to_payload(self) -> dict:
        """Display projection only; this payload does not restore live authority."""
        return {"workspace": str(self.workspace), "primary_file": self.primary_file,
                "write_allow_patterns": list(self.write_allow_patterns)}


__all__ = ["CodingScope"]
